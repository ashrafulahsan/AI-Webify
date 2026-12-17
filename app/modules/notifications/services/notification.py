"""Business logic for notifications: writing, sending and measuring them.

Ported from bwin's `NotificationService`. The service owns the transaction:
a notification and the recipient rows that give it an audience commit
together or not at all.

What changed on the way:

- **Text is translated.** The title, short message and details are written
  in the request language under `labels.notification.<id hex>.*`; the
  row's columns hold the default language and change only when the edit is
  made in it.
- **The picture is a library file** (`image_media_id`), chosen with the
  media picker, rather than bwin's `image_url`.
- **A published notification can still be translated.** Its wording is
  frozen, as in bwin, except in a language that has none of its own yet:
  a notice published at once would otherwise never reach a second
  language.
"""

import logging
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, Language, SortOrder
from app.core.exceptions import (
    BadRequestException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message, get_current_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.media.constants import MediaType
from app.modules.media.services.picker import MediaPicker
from app.modules.notifications.constants import (
    FROZEN_ONCE_PUBLISHED,
    LABEL_FIELDS,
    NOTIFICATION_SEARCH_FIELDS,
    TARGETED_DELIVERY_TYPES,
    DeliveryType,
    NotificationPriority,
    NotificationType,
    delivery_label,
    notification_label_key,
)
from app.modules.notifications.labels import notification_label, notification_text
from app.modules.notifications.models.notification import Notification
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.notifications.repositories.notification import (
    NotificationRepository,
)
from app.modules.notifications.repositories.notification_recipient import (
    NotificationRecipientRepository,
)
from app.modules.notifications.schemas.notification import (
    NotificationCreate,
    NotificationStatistics,
    NotificationUpdate,
)
from app.modules.notifications.services.notification_recipient import (
    NotificationRecipientService,
)
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: What a notification's picture may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})

#: Fields an update may not empty: an explicit null leaves them alone.
NOT_NULL_FIELDS = (
    "title",
    "short_message",
    "details_content",
    "delivery_type",
    "priority",
    "has_details_page",
    "is_active",
)

#: Left out of a withdrawn notification's logged snapshot: the body can be a
#: page long, and the labels keep it.
UNLOGGED_COLUMNS = ("details_content",)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def check_audience(delivery: DeliveryType, target_ids: list[uuid.UUID]) -> None:
    """Targets must match the delivery: a targeted one with none would reach
    nobody while reporting success, and targets on a global one mean the
    caller meant something else."""
    if delivery in TARGETED_DELIVERY_TYPES and not target_ids:
        raise ValidationException(
            Message("notifications.targets_required", delivery=delivery_label(delivery))
        )
    if delivery is DeliveryType.GLOBAL and target_ids:
        raise ValidationException(Message("notifications.global_takes_no_targets"))


def check_window(publish_at: datetime | None, expires_at: datetime | None) -> None:
    if publish_at is not None and expires_at is not None and expires_at <= publish_at:
        raise ValidationException(Message("notifications.expiry_before_publication"))


def _targets(notification: Notification) -> list[uuid.UUID]:
    return [uuid.UUID(str(target)) for target in notification.target_ids or []]


class NotificationService:
    """Writes, edits and withdraws notifications. Every method that writes
    commits."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = NotificationRepository(session)
        self.recipients = NotificationRecipientRepository(session)
        self.audience = NotificationRecipientService(session)
        self.activity = ActivityLogService(session, ActivityModule.NOTIFICATIONS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, notification_id: uuid.UUID) -> Notification:
        return await self.repository.get_or_raise(notification_id)

    async def list_notifications(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        notification_type: NotificationType | None = None,
        delivery_type: DeliveryType | None = None,
        priority: NotificationPriority | None = None,
        created_by: uuid.UUID | None = None,
        is_active: bool | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Notification], int]:
        """One page of notifications, newest first unless `sort_by` says
        otherwise."""
        filters: list[Filter] = []
        if notification_type is not None:
            filters.append(Filter.eq("notification_type", notification_type.value))
        if delivery_type is not None:
            filters.append(Filter.eq("delivery_type", delivery_type.value))
        if priority is not None:
            filters.append(Filter.eq("priority", priority.value))
        if created_by is not None:
            filters.append(Filter.eq("created_by", created_by))
        if is_active is not None:
            filters.append(Filter.eq("is_active", is_active))
        if date_from is not None:
            filters.append(Filter.gte("created_at", date_from))
        if date_to is not None:
            filters.append(Filter.lte("created_at", date_to))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=NOTIFICATION_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def statistics(self, notification_id: uuid.UUID) -> NotificationStatistics:
        """Engagement for one notification, counted from its recipients
        rather than read off the counters: this is where the numbers are
        scrutinised."""
        await self.get(notification_id)
        figures = await self.recipients.engagement(notification_id)
        total = figures["total_recipients"]

        def share(part: int) -> float:
            return round(part / total * 100, 1) if total else 0.0

        return NotificationStatistics(
            **figures,
            read_percentage=share(figures["total_reads"]),
            detail_view_percentage=share(figures["unique_detail_viewers"]),
        )

    async def list_recipients(
        self,
        notification_id: uuid.UUID,
        pagination: SupportsPagination,
        *,
        is_read: bool | None = None,
    ) -> tuple[list[NotificationRecipient], int]:
        await self.get(notification_id)
        return await self.recipients.paginate_recipients(
            notification_id, pagination, is_read=is_read
        )

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: NotificationCreate, *, actor: "User | None" = None
    ) -> Notification:
        """Write an announcement and send it, in one transaction."""
        check_audience(payload.delivery_type, payload.target_ids)
        check_window(payload.publish_at, payload.expires_at)
        await self._check_targets(payload.delivery_type, payload.target_ids)
        if payload.image_media_id is not None:
            await self.picker.pick_one(
                payload.image_media_id, actor=actor, accept=IMAGE_TYPES
            )

        details = payload.details_content or payload.short_message
        notification = await self.repository.create(
            title=payload.title,
            short_message=payload.short_message,
            details_content=details,
            notification_type=NotificationType.ADMIN.value,
            delivery_type=payload.delivery_type.value,
            target_ids=[str(target) for target in payload.target_ids],
            priority=payload.priority.value,
            icon=payload.icon,
            image_media_id=payload.image_media_id,
            has_details_page=payload.has_details_page,
            is_active=payload.is_active,
            publish_at=payload.publish_at,
            expires_at=payload.expires_at,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        # Keyed by id, which the flush in `create` has just assigned.
        await self.labels.write(
            get_current_language(),
            {
                notification_label_key(notification.id, "title"): payload.title,
                notification_label_key(
                    notification.id, "short_message"
                ): payload.short_message,
                notification_label_key(notification.id, "details_content"): details,
            },
        )
        total = await self.audience.resolve(notification, payload.target_ids)

        await self.activity.record(
            ActivityAction.CREATE,
            entity=notification,
            description=Message(
                "activity.notifications.created",
                notification=notification_label(notification),
                total=total,
            ),
            new_values={
                **snapshot(notification, exclude=UNLOGGED_COLUMNS),
                "total_recipients": total,
            },
        )
        await self.session.commit()
        self.labels.publish()
        logger.info("Sent notification %s to %s recipient(s)", notification.id, total)
        return await self.repository.reload(notification)

    async def update(
        self,
        notification_id: uuid.UUID,
        payload: NotificationUpdate,
        *,
        actor: "User | None" = None,
    ) -> Notification:
        """Change a notification; see `NotificationUpdate` for what may
        change once it is published. A field sent as it already reads is no
        change, and an update that changes nothing writes and logs nothing.
        """
        notification = await self.get(notification_id)
        changes = payload.model_dump(exclude_unset=True)
        for field in NOT_NULL_FIELDS:
            if field in changes and changes[field] is None:
                changes.pop(field)

        language = get_current_language()
        labels = {
            field: value
            for field in LABEL_FIELDS
            if field in changes
            and (value := changes.pop(field)) != notification_text(notification, field)
        }
        current_targets = _targets(notification)
        delivery = DeliveryType(
            changes.pop("delivery_type", None) or notification.delivery_type
        )
        targets = (
            list(changes.pop("target_ids") or [])
            if "target_ids" in changes
            else current_targets
        )
        rebuild = delivery.value != notification.delivery_type or set(targets) != set(
            current_targets
        )
        if "priority" in changes:
            changes["priority"] = changes["priority"].value
        changes = {
            field: value
            for field, value in changes.items()
            if value != getattr(notification, field)
        }
        if not changes and not labels and not rebuild:
            return notification

        if notification.is_published:
            await self._check_published_edit(notification, changes, labels, language)
            if rebuild:
                raise BadRequestException(
                    Message("notifications.published_audience_frozen")
                )
        if rebuild:
            check_audience(delivery, targets)
            await self._check_targets(delivery, targets)
            changes["delivery_type"] = delivery.value
            changes["target_ids"] = [str(target) for target in targets]
        check_window(
            changes.get("publish_at", notification.publish_at),
            changes.get("expires_at", notification.expires_at),
        )
        if changes.get("image_media_id") is not None:
            await self.picker.pick_one(
                changes["image_media_id"], actor=actor, accept=IMAGE_TYPES
            )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        columns = dict(changes)
        if language is DEFAULT_LANGUAGE:
            columns.update(labels)
        before = snapshot(notification, fields=changes.keys())
        before.update(
            {field: notification_text(notification, field) for field in labels}
        )

        updated = await self.repository.update(
            notification, **columns, updated_by=_actor_id(actor)
        )
        if labels:
            await self.labels.write(
                language,
                {
                    notification_label_key(updated.id, field): value
                    for field, value in labels.items()
                },
            )
        total = await self.audience.rebuild(updated, targets) if rebuild else None

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=(
                Message(
                    "activity.notifications.audience_rebuilt",
                    notification=notification_label(updated),
                    total=total,
                )
                if rebuild
                else Message(
                    "activity.notifications.updated",
                    notification=notification_label(updated),
                )
            ),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        self.labels.publish()
        return await self.repository.reload(updated)

    async def delete(
        self, notification_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Withdraw a notification: a soft delete, which takes it out of
        every recipient's list at once, their rows untouched. Its labels
        stay, for a restore."""
        notification = await self.get(notification_id)
        before = snapshot(notification, exclude=UNLOGGED_COLUMNS)

        await self.repository.soft_delete(notification)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=notification,
            description=Message(
                "activity.notifications.deleted",
                notification=notification_label(notification),
            ),
            old_values=before,
        )
        await self.session.commit()

    async def restore(
        self, notification_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Notification:
        """Undo a withdrawal: every recipient sees it again, as it was."""
        notification = await self.repository.get_or_raise(
            notification_id, include_deleted=True
        )
        restored = await self.repository.restore(notification)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.notifications.restored",
                notification=notification_label(restored),
            ),
            new_values={"deleted_at": None},
        )
        await self.session.commit()
        return await self.repository.reload(restored)

    # -- Helpers --------------------------------------------------------

    async def _check_targets(
        self, delivery: DeliveryType, target_ids: list[uuid.UUID]
    ) -> None:
        """Every target must exist before anything is written: one that
        does not would shrink the audience while reporting success."""
        if delivery is DeliveryType.ROLE:
            missing = set(target_ids) - await self.recipients.known_role_ids(target_ids)
            key = "notifications.unknown_roles"
        elif delivery is DeliveryType.USER:
            missing = set(target_ids) - await self.recipients.known_user_ids(target_ids)
            key = "notifications.unknown_users"
        else:
            return
        if missing:
            ids = ", ".join(str(target) for target in target_ids if target in missing)
            raise NotFoundException(message=Message(key, ids=ids))

    async def _check_published_edit(
        self,
        notification: Notification,
        changes: dict[str, Any],
        labels: dict[str, Any],
        language: Language,
    ) -> None:
        """Refuse what would rewrite a published notification.

        `changes` and `labels` hold only what differs. The wording may
        still be given in a language that has none of its own yet: that
        translates it rather than rewrites it.
        """
        frozen = sorted((FROZEN_ONCE_PUBLISHED & changes.keys()) | labels.keys())
        if not frozen:
            return
        if not FROZEN_ONCE_PUBLISHED & changes.keys() and not (
            await self._has_own_wording(notification, list(labels), language)
        ):
            return
        raise BadRequestException(
            Message("notifications.published_frozen", fields=", ".join(frozen))
        )

    async def _has_own_wording(
        self, notification: Notification, fields: list[str], language: Language
    ) -> bool:
        """Whether any of these fields already reads in this very language.

        That is a label of its own, not one borrowed from the default. In
        the default language the row's columns count too - unless the field
        has a label only in other languages, which means it was first
        written in one of those and the columns hold that text.
        """
        repository = self.labels.repository
        for field in fields:
            key = notification_label_key(notification.id, field)
            if await repository.get_by_key(key, language) is not None:
                return True
            if language is DEFAULT_LANGUAGE:
                elsewhere = [
                    await repository.get_by_key(key, other)
                    for other in Language
                    if other is not DEFAULT_LANGUAGE
                ]
                if all(label is None for label in elsewhere):
                    return True
        return False
