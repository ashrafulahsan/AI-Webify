"""Business logic for the newsletter.

Ported from bwin's `SubscriptionService`. Two things govern the file.

**The public half must not leak the list.** `subscribe` returns nothing in
every case (a new address, a known one, one in its cooldown), because the
route replies with one fixed sentence either way. What actually happened
goes to the activity log, where the person asking cannot see it.

**Joining and leaving are transitions, not a settable column.** Nothing here
lets a caller assign `status`. Every move goes through a method that records
who did it and when.

Beyond bwin, the signup is rate limited per connection, as the contact form
is. The limit counts the activity log's signup entries, which every request
leaves whatever came of it: counting only the links sent would let a caller
tell a subscribed address (no link, no count) from any other.
"""

import logging
import secrets
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as config
from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
    TooManyRequestsException,
)
from app.core.i18n import Message, get_current_language
from app.core.security import token_fingerprint
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.settings.services.setting import SettingService
from app.modules.subscriptions.constants import (
    DEFAULT_CONFIRM_PATH,
    DEFAULT_RATE_LIMIT_MAX,
    DEFAULT_RATE_LIMIT_WINDOW_MINUTES,
    DEFAULT_UNSUBSCRIBE_PATH,
    MAILABLE_STATUSES,
    SUBSCRIPTION_CONFIRMATION_COOLDOWN,
    SUBSCRIPTION_CONFIRMATION_TTL,
    SUBSCRIPTION_SEARCH_FIELDS,
    SUBSCRIPTION_TOKEN_BYTES,
    NewsletterSettingKey,
    SubscriptionSource,
    SubscriptionStatus,
)
from app.modules.subscriptions.delivery import ConfirmationLinkSender, default_sender
from app.modules.subscriptions.models.subscription import Subscription
from app.modules.subscriptions.repositories.subscription import (
    SubscriptionRepository,
)
from app.modules.subscriptions.schemas.subscription import (
    SubscribeRequest,
    SubscriptionCreate,
    SubscriptionStatistics,
    SubscriptionUpdate,
)
from app.modules.subscriptions.tokens import (
    build_unsubscribe_token,
    parse_unsubscribe_token,
)
from app.modules.users.constants import normalize_email
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: The activity entries a public signup leaves, one per request whatever
#: came of it. The rate limit counts these.
SIGNUP_ACTIVITY_KEYS = (
    "activity.subscriptions.requested",
    "activity.subscriptions.requested_again",
    "activity.subscriptions.request_ignored_subscribed",
    "activity.subscriptions.request_ignored_recent",
)

#: Columns an update may write; `None` is "leave it alone" for these, since
#: they cannot be empty.
NOT_NULL_FIELDS = ("email", "language")


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


class SubscriptionService:
    """Runs the signup process and the administration of the list.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(
        self, session: AsyncSession, sender: ConfirmationLinkSender | None = None
    ) -> None:
        self.session = session
        self.repository = SubscriptionRepository(session)
        self.settings = SettingService(session)
        self.activity = ActivityLogService(session, ActivityModule.SUBSCRIPTIONS)
        self.sender = sender or default_sender

    # -- The public process ---------------------------------------------

    async def subscribe(
        self, payload: SubscribeRequest, *, ip_address: str | None = None
    ) -> None:
        """Take a signup from the website.

        Returns nothing in every case, on purpose (see the module docstring).
        An address already on the list is sent nothing: confirming it again
        would only tell the sender of the form that it is there.
        """
        await self._enforce_rate_limit(ip_address)

        language = (payload.language or get_current_language()).value
        # Deleted rows included: `email` is unique table-wide, so a deleted
        # row still holds the address and is revived rather than duplicated.
        existing = await self.repository.get_by_email(
            payload.email, include_deleted=True
        )

        if existing is None:
            await self._start_new(payload, language, ip_address)
        elif existing.deleted_at is None and existing.is_confirmed:
            logger.info("Newsletter signup for an address already on the list")
            await self._note_ignored(
                existing,
                Message(
                    "activity.subscriptions.request_ignored_subscribed",
                    email=existing.email,
                ),
            )
        elif not self._may_resend(existing):
            logger.info("Newsletter confirmation is in its cooldown")
            await self._note_ignored(
                existing,
                Message(
                    "activity.subscriptions.request_ignored_recent",
                    email=existing.email,
                ),
            )
        else:
            await self._resume(existing, payload, language, ip_address)

    async def _start_new(
        self, payload: SubscribeRequest, language: str, ip_address: str | None
    ) -> None:
        """The first time this address has been seen."""
        token = self._new_token()
        moment = utc_now()
        subscription = await self.repository.add_pending(
            email=payload.email,
            name=payload.name,
            source=payload.source or SubscriptionSource.WEBSITE.value,
            language=language,
            status=SubscriptionStatus.PENDING.value,
            confirmation_token_hash=token_fingerprint(token),
            confirmation_expires_at=moment + SUBSCRIPTION_CONFIRMATION_TTL,
            confirmation_sent_at=moment,
            signup_ip=ip_address,
        )
        if subscription is None:
            # Another request for the same address wrote it a moment ago and
            # sent its link; this one is a repeat.
            await self.activity.record(
                ActivityAction.SUBSCRIBE,
                entity_type=Subscription.__name__,
                description=Message(
                    "activity.subscriptions.request_ignored_recent",
                    email=payload.email,
                ),
            )
            await self.session.commit()
            return

        await self.activity.record(
            ActivityAction.SUBSCRIBE,
            entity=subscription,
            description=Message(
                "activity.subscriptions.requested", email=subscription.email
            ),
            new_values=snapshot(subscription),
        )
        await self.session.commit()
        await self._deliver(subscription, token)

    async def _resume(
        self,
        subscription: Subscription,
        payload: SubscribeRequest,
        language: str,
        ip_address: str | None,
    ) -> None:
        """A known address asking again.

        One path for three cases, as in bwin: a pending signup whose link was
        lost, somebody who unsubscribed (or bounced) and changed their mind,
        and a row an administrator deleted. All three end up pending with a
        fresh link, because all three still have to prove they want this.
        """
        token = self._new_token()
        moment = utc_now()
        changes: dict[str, Any] = {
            "status": SubscriptionStatus.PENDING.value,
            "language": language,
            "confirmation_token_hash": token_fingerprint(token),
            "confirmation_expires_at": moment + SUBSCRIPTION_CONFIRMATION_TTL,
            "confirmation_sent_at": moment,
            # Leaving is over: the row must not read as both pending and
            # unsubscribed.
            "unsubscribed_at": None,
            "unsubscribe_reason": None,
            "deleted_at": None,
        }
        if payload.name:
            changes["name"] = payload.name
        if ip_address:
            changes["signup_ip"] = ip_address

        previous = subscription.status
        updated = await self.repository.update(subscription, **changes)

        await self.activity.record(
            ActivityAction.SUBSCRIBE,
            entity=updated,
            description=Message(
                "activity.subscriptions.requested_again", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status},
        )
        await self.session.commit()
        await self._deliver(updated, token)

    async def _note_ignored(self, subscription: Subscription, text: Message) -> None:
        """Log a signup that wrote and sent nothing, so it is seen by staff
        and counted by the rate limit like any other."""
        await self.activity.record(
            ActivityAction.SUBSCRIBE, entity=subscription, description=text
        )
        await self.session.commit()

    @staticmethod
    def _may_resend(subscription: Subscription) -> bool:
        """Throttle per address, so the form cannot flood an inbox. A deleted
        row's last link does not count: it was another life."""
        sent = subscription.confirmation_sent_at
        return (
            subscription.deleted_at is not None
            or sent is None
            or utc_now() - sent >= SUBSCRIPTION_CONFIRMATION_COOLDOWN
        )

    async def _enforce_rate_limit(self, ip_address: str | None) -> None:
        """Refuse a connection signing up faster than a person would.

        Counted in the activity log, where every signup leaves an entry, and
        so across every worker and restart. A request with no address is let
        through, or the form would break behind a proxy that strips it.
        """
        if not ip_address:
            return

        maximum = await self.settings.integer(
            NewsletterSettingKey.RATE_LIMIT_MAX, DEFAULT_RATE_LIMIT_MAX
        )
        if maximum <= 0:
            return
        minutes = max(
            await self.settings.integer(
                NewsletterSettingKey.RATE_LIMIT_WINDOW_MINUTES,
                DEFAULT_RATE_LIMIT_WINDOW_MINUTES,
            ),
            1,
        )

        recent = await self.repository.count_signups_from_address_since(
            ip_address, utc_now() - timedelta(minutes=minutes), SIGNUP_ACTIVITY_KEYS
        )
        if recent >= maximum:
            logger.warning(
                "Newsletter signup rate limit reached: %s signups in %s minutes",
                recent,
                minutes,
            )
            # Vague about the numbers on purpose: publishing the window is
            # publishing how to pace a script under it.
            raise TooManyRequestsException(Message("subscriptions.rate_limited"))

    async def confirm(self, token: str) -> Subscription:
        """Spend a confirmation link and put the address on the list.

        Unlike `subscribe`, this does say when a link is bad: the token is
        the secret, so whoever holds one has proved what the vague answer
        protects, and someone following a stale link needs telling.
        """
        subscription = await self.repository.get_by_confirmation_token(
            token_fingerprint(token)
        )
        if subscription is None:
            raise NotFoundException(
                message=Message("subscriptions.confirmation_link_invalid")
            )
        if subscription.confirmation_expired:
            raise BadRequestException(
                Message("subscriptions.confirmation_link_expired")
            )

        previous = subscription.status
        updated = await self.repository.update(
            subscription,
            status=SubscriptionStatus.SUBSCRIBED.value,
            confirmed_at=utc_now(),
            # Spent: the same link must not work twice.
            confirmation_token_hash=None,
            confirmation_expires_at=None,
        )

        await self.activity.record(
            ActivityAction.VERIFY,
            entity=updated,
            description=Message(
                "activity.subscriptions.confirmed", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status},
        )
        await self.session.commit()
        return updated

    async def unsubscribe(
        self, token: str, *, reason: str | None = None
    ) -> Subscription:
        """Honour an unsubscribe link.

        Unsubscribing twice is not an error, as in bwin: the reader asked to
        be off the list, so being off it is the right answer to a second
        click. A deleted row is found too: an administrator tidying the list
        must not stop a link from working.
        """
        subscription_id = parse_unsubscribe_token(token)
        subscription = (
            await self.repository.get(subscription_id, include_deleted=True)
            if subscription_id is not None
            else None
        )
        if subscription is None:
            raise NotFoundException(
                message=Message("subscriptions.unsubscribe_link_invalid")
            )

        if subscription.status == SubscriptionStatus.UNSUBSCRIBED:
            return subscription

        previous = subscription.status
        updated = await self._leave(subscription, reason=reason)

        await self.activity.record(
            ActivityAction.UNSUBSCRIBE,
            entity=updated,
            description=Message(
                "activity.subscriptions.unsubscribed", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status, "unsubscribe_reason": reason},
        )
        await self.session.commit()
        return updated

    async def _leave(
        self, subscription: Subscription, *, reason: str | None, **extra: Any
    ) -> Subscription:
        """The change the public and the administrative unsubscribe share."""
        return await self.repository.update(
            subscription,
            status=SubscriptionStatus.UNSUBSCRIBED.value,
            unsubscribed_at=utc_now(),
            unsubscribe_reason=reason,
            # An outstanding confirmation link is void: somebody who just
            # left must not walk back in through an old email.
            confirmation_token_hash=None,
            confirmation_expires_at=None,
            **extra,
        )

    # -- Links ----------------------------------------------------------

    async def _deliver(self, subscription: Subscription, token: str) -> None:
        """Send the confirmation link, once the row is safely committed."""
        link = await self._page_link(
            NewsletterSettingKey.CONFIRM_PATH, DEFAULT_CONFIRM_PATH, token
        )
        await self.sender.send(subscription.email, link, language=subscription.language)

    async def unsubscribe_link(self, subscription: Subscription) -> str:
        """The unsubscribe URL for one subscriber: what a send puts in every
        message's footer. The token is derived, so this works for any
        subscriber at any time."""
        return await self._page_link(
            NewsletterSettingKey.UNSUBSCRIBE_PATH,
            DEFAULT_UNSUBSCRIBE_PATH,
            build_unsubscribe_token(subscription.id),
        )

    async def _page_link(self, key: str, default: str, token: str) -> str:
        """A link to one of the website's newsletter pages, carrying `token`.

        The page is a setting: a path on the website (`FRONTEND_URL` before
        it) or a full address. Without `FRONTEND_URL` a path makes no link,
        so the bare token is given instead; it is enough to finish the flow
        through the API.
        """
        page = await self.settings.text(key, default)
        if "://" not in page:
            if not config.frontend_url:
                return f"(no FRONTEND_URL configured) token={token}"
            page = f"{config.frontend_url.rstrip('/')}/{page.lstrip('/')}"
        separator = "&" if "?" in page else "?"
        return f"{page}{separator}token={token}"

    @staticmethod
    def _new_token() -> str:
        return secrets.token_urlsafe(SUBSCRIPTION_TOKEN_BYTES)

    # -- Administration: reads ------------------------------------------

    async def get(self, subscription_id: uuid.UUID) -> Subscription:
        return await self.repository.get_or_raise(subscription_id)

    async def get_by_email(
        self, email: str, *, include_deleted: bool = False
    ) -> Subscription:
        """Find an address, matching whatever its casing."""
        subscription = await self.repository.get_by_email(
            normalize_email(email), include_deleted=include_deleted
        )
        if subscription is None:
            raise NotFoundException("subscription")
        return subscription

    async def list_subscriptions(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        status: SubscriptionStatus | None = None,
        source: str | None = None,
        language: str | None = None,
        mailable_only: bool = False,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Subscription], int]:
        """One page of the list, newest first unless `sort_by` says
        otherwise. `mailable_only` is who a send would reach, filtered in
        SQL so the pages and the total agree."""
        filters: list[Filter] = []
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if source:
            filters.append(Filter.eq("source", source))
        if language:
            filters.append(Filter.eq("language", language))
        if mailable_only:
            filters.append(Filter.in_("status", [s.value for s in MAILABLE_STATUSES]))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=SUBSCRIPTION_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def statistics(self) -> SubscriptionStatistics:
        return SubscriptionStatistics.from_counts(
            await self.repository.count_by_status(),
            await self.repository.count_by_source(),
        )

    # -- Administration: writes -----------------------------------------

    async def create(
        self, payload: SubscriptionCreate, *, actor: "User | None" = None
    ) -> Subscription:
        """Add an address directly, already confirmed.

        An administrator typing an address in asserts that it asked to be
        here, so nothing is sent: `confirmed_at` records the assertion and
        the activity log who made it.
        """
        await self._check_email_free(payload.email)

        actor_id = _actor_id(actor)
        subscription = await self.repository.create(
            email=payload.email,
            name=payload.name,
            source=payload.source or SubscriptionSource.ADMIN.value,
            language=(payload.language or DEFAULT_LANGUAGE).value,
            status=SubscriptionStatus.SUBSCRIBED.value,
            confirmed_at=utc_now(),
            created_by=actor_id,
            updated_by=actor_id,
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=subscription,
            description=Message(
                "activity.subscriptions.created", email=subscription.email
            ),
            new_values=snapshot(subscription),
        )
        await self.session.commit()
        return subscription

    async def update(
        self,
        subscription_id: uuid.UUID,
        payload: SubscriptionUpdate,
        *,
        actor: "User | None" = None,
    ) -> Subscription:
        """Correct the address, name, source or language.

        Only what is sent and differs from the row is written; an update
        that changes nothing writes and logs nothing.
        """
        subscription = await self.repository.get_or_raise(subscription_id)

        changes = payload.model_dump(exclude_unset=True)
        for name in NOT_NULL_FIELDS:
            if name in changes and changes[name] is None:
                del changes[name]
        if changes.get("language") is not None:
            changes["language"] = payload.language.value  # type: ignore[union-attr]

        before = snapshot(subscription, fields=changes.keys())
        old_values, new_values = diff(before, snapshot(changes))
        if not old_values and not new_values:
            return subscription

        if "email" in new_values:
            await self._check_email_free(changes["email"], exclude_id=subscription.id)

        updated = await self.repository.update(
            subscription,
            **{name: changes[name] for name in new_values},
            updated_by=_actor_id(actor),
        )
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message("activity.subscriptions.updated", email=updated.email),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        return updated

    async def mark_subscribed(
        self, subscription_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Subscription:
        """Confirm an address by hand: one that asked in person or by reply,
        or a pending signup whose link never arrived (webify sends no mail
        yet)."""
        subscription = await self.repository.get_or_raise(subscription_id)
        if subscription.is_confirmed:
            raise ConflictException(
                Message("subscriptions.already_subscribed", email=subscription.email)
            )

        previous = subscription.status
        updated = await self.repository.update(
            subscription,
            status=SubscriptionStatus.SUBSCRIBED.value,
            confirmed_at=subscription.confirmed_at or utc_now(),
            unsubscribed_at=None,
            unsubscribe_reason=None,
            confirmation_token_hash=None,
            confirmation_expires_at=None,
            updated_by=_actor_id(actor),
        )

        await self.activity.record(
            ActivityAction.SUBSCRIBE,
            entity=updated,
            description=Message(
                "activity.subscriptions.confirmed_by_hand", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status},
        )
        await self.session.commit()
        return updated

    async def mark_unsubscribed(
        self,
        subscription_id: uuid.UUID,
        *,
        reason: str | None = None,
        actor: "User | None" = None,
    ) -> Subscription:
        """Take an address off the list on its owner's behalf: somebody who
        replied "take me off" should not have to find the link."""
        subscription = await self.repository.get_or_raise(subscription_id)
        if subscription.status == SubscriptionStatus.UNSUBSCRIBED:
            raise ConflictException(
                Message("subscriptions.already_unsubscribed", email=subscription.email)
            )

        previous = subscription.status
        updated = await self._leave(
            subscription, reason=reason, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UNSUBSCRIBE,
            entity=updated,
            description=Message(
                "activity.subscriptions.unsubscribed_on_request", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status, "unsubscribe_reason": reason},
        )
        await self.session.commit()
        return updated

    async def mark_bounced(
        self, subscription_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Subscription:
        """Retire an address that mail keeps failing to reach: mailing a dead
        address is what costs the live ones their deliverability."""
        subscription = await self.repository.get_or_raise(subscription_id)
        if subscription.status == SubscriptionStatus.BOUNCED:
            raise ConflictException(
                Message("subscriptions.already_bounced", email=subscription.email)
            )

        previous = subscription.status
        updated = await self.repository.update(
            subscription,
            status=SubscriptionStatus.BOUNCED.value,
            updated_by=_actor_id(actor),
        )

        await self.activity.record(
            ActivityAction.STATUS_CHANGE,
            entity=updated,
            description=Message(
                "activity.subscriptions.marked_bounced", email=updated.email
            ),
            old_values={"status": previous},
            new_values={"status": updated.status},
        )
        await self.session.commit()
        return updated

    async def delete(
        self, subscription_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Soft delete, for a row that should not have been created.

        Not how somebody leaves the list: that is `mark_unsubscribed`, which
        keeps the record of their request. The deleted row still holds its
        address, and its unsubscribe link still works.
        """
        subscription = await self.repository.get_or_raise(subscription_id)
        before = snapshot(subscription)

        await self.repository.soft_delete(subscription)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=subscription,
            description=Message(
                "activity.subscriptions.deleted", email=subscription.email
            ),
            old_values=before,
        )
        await self.session.commit()

    async def restore(
        self, subscription_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Subscription:
        """Undo a delete; the subscription comes back as it was."""
        subscription = await self.repository.get_or_raise(
            subscription_id, include_deleted=True
        )
        restored = await self.repository.restore(subscription)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.subscriptions.restored", email=restored.email
            ),
            new_values={"status": restored.status},
        )
        await self.session.commit()
        return restored

    # -- Helpers --------------------------------------------------------

    async def _check_email_free(
        self, email: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """Refuse an address another row holds, saying so plainly when that
        row is deleted: it has to be restored, not added again."""
        holder = await self.repository.email_holder(email, exclude_id=exclude_id)
        if holder is None:
            return
        if holder.deleted_at is not None:
            raise ConflictException(
                Message("subscriptions.email_in_trash", email=email)
            )
        raise ConflictException(Message("subscriptions.email_taken", email=email))
