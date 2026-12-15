"""Business logic for users."""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.i18n import Message
from app.core.security import hash_password, verify_password
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.roles.constants import DEFAULT_SIGNUP_ROLE
from app.modules.roles.labels import role_label
from app.modules.roles.models.role import Role
from app.modules.roles.policy import ensure_can_choose_roles, ensure_can_hand_out
from app.modules.roles.repositories.role import RoleRepository
from app.modules.users.constants import SOCIAL_PROVIDERS, UserStatus
from app.modules.users.models.user import User
from app.modules.users.models.user_identity import UserIdentity
from app.modules.users.models.user_role import user_roles
from app.modules.users.repositories.user import UserRepository
from app.modules.users.schemas.user import (
    PasswordSet,
    SocialLogin,
    UserCreate,
    UserUpdate,
)
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

logger = logging.getLogger(__name__)


class UserService:
    """Coordinates user reads, writes, role assignment and social linking."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = UserRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.USERS)
        self.roles = RoleRepository(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, user_id: uuid.UUID) -> User:
        return await self.repository.get_or_raise(user_id)

    async def get_by_identifier(self, identifier: str) -> User:
        """Look a user up by email or phone, whichever they supplied."""
        user = await self.repository.get_by_identifier(identifier)
        if user is None:
            raise NotFoundException("user")
        return user

    async def list_users(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        status: UserStatus | None = None,
        role_slug: str | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[User], int]:
        filters = []
        if status:
            filters.append(Filter.eq("status", status.value))

        if role_slug:
            role = await self.roles.get_by_slug(role_slug)
            if role is None:
                raise BadRequestException(Message("roles.unknown", role=role_slug))
            filters.append(Filter.in_("id", await self._user_ids_for_role(role.id)))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=["email", "phone", "first_name", "last_name"],
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def _user_ids_for_role(self, role_id: uuid.UUID) -> list[uuid.UUID]:
        result = await self.session.execute(
            select(user_roles.c.user_id).where(user_roles.c.role_id == role_id)
        )
        return list(result.scalars().all())

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: UserCreate, *, actor: User | None = None) -> User:
        """Create an account; `actor` is the signed-in caller, if any.

        Checked before anything is written: a caller choosing the new
        account's roles must be able to assign them - see `roles.policy`.
        """
        await self._guard_identifiers(payload.email, payload.phone)

        if payload.role_ids:
            roles = await self._resolve_roles(payload.role_ids)
            if actor is not None:
                ensure_can_choose_roles(actor, roles)
            role_ids = [role.id for role in roles]
        else:
            role_ids = [await self._default_role_id()]

        user = await self.repository.create(
            email=payload.email,
            phone=payload.phone,
            password_hash=hash_password(payload.password) if payload.password else None,
            first_name=payload.first_name,
            last_name=payload.last_name,
            avatar_url=payload.avatar_url,
            bio=payload.bio,
            language=payload.language.value,
            status=payload.status.value,
            is_public=payload.is_public,
        )

        await self.repository.assign_roles(user.id, role_ids)

        await self.activity.record(
            ActivityAction.CREATE,
            entity=user,
            description=Message(
                "activity.users.created", user=user.email or user.phone
            ),
            # `snapshot` drops `password_hash` on the way past: the field name
            # matches a sensitive fragment, so it is replaced rather than
            # stored, here and everywhere else a user is logged.
            new_values=snapshot(user),
        )
        await self.session.commit()
        await self.session.refresh(user)

        logger.info("Created user %s", user.id)
        return user

    async def update(self, user_id: uuid.UUID, payload: UserUpdate) -> User:
        user = await self.repository.get_or_raise(user_id)
        changes = payload.model_dump(exclude_unset=True)

        if not changes:
            return user

        await self._guard_identifiers(
            changes.get("email"), changes.get("phone"), exclude_id=user.id
        )

        # Neither identifier may be cleared if it would leave the account
        # with no way to sign in - the database CHECK would reject it anyway,
        # but as an opaque IntegrityError rather than a useful message.
        resulting_email = changes.get("email", user.email)
        resulting_phone = changes.get("phone", user.phone)
        if not resulting_email and not resulting_phone:
            raise BadRequestException(Message("users.identifier_required"))

        if "language" in changes and changes["language"] is not None:
            changes["language"] = changes["language"].value
        if "status" in changes and changes["status"] is not None:
            changes["status"] = changes["status"].value
        # NOT NULL, so an explicit `null` reads as "leave it alone".
        if "is_public" in changes and changes["is_public"] is None:
            changes.pop("is_public")

        before = snapshot(user, fields=changes.keys())
        updated = await self.repository.update(user, **changes)
        old_values, new_values = diff(before, snapshot(updated, fields=changes.keys()))

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.users.updated",
                    fields=sorted(new_values),
                    user=updated.email or updated.phone,
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        return updated

    async def set_password(self, user_id: uuid.UUID, payload: PasswordSet) -> User:
        """Set or replace a password.

        An account that already has one must prove it, so a hijacked session
        cannot lock the owner out. An account created through Google has none
        yet and can set one straight away.
        """
        user = await self.repository.get_or_raise(user_id)

        if user.has_password:
            if not payload.current_password:
                raise BadRequestException(Message("users.current_password_required"))
            if not verify_password(payload.current_password, user.password_hash):
                raise ForbiddenException(Message("users.current_password_incorrect"))

        # Read before the write: `update` mutates this same instance, so
        # afterwards there is no "before" left to record.
        had_password = user.has_password

        updated = await self.repository.update(
            user, password_hash=hash_password(payload.new_password)
        )

        await self.activity.record(
            ActivityAction.PASSWORD_CHANGE,
            entity=updated,
            description=Message("activity.users.password_set", name=updated.full_name),
            # Deliberately no values: that the password changed is the fact
            # worth keeping, and neither side of it may be written down.
            new_values={"had_password_before": had_password},
        )
        await self.session.commit()

        logger.info("Password changed for user %s", user.id)
        return updated

    async def delete(self, user_id: uuid.UUID) -> None:
        user = await self.repository.get_or_raise(user_id)
        before = snapshot(user)
        await self.repository.soft_delete(user)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=user,
            description=Message(
                "activity.users.deleted", user=user.email or user.phone
            ),
            old_values=before,
        )
        await self.session.commit()

    async def restore(self, user_id: uuid.UUID) -> User:
        user = await self.repository.get_or_raise(user_id, include_deleted=True)
        restored = await self.repository.restore(user)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.users.restored", user=restored.email or restored.phone
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    async def record_login(self, user_id: uuid.UUID) -> User:
        user = await self.repository.get_or_raise(user_id)
        updated = await self.repository.update(user, last_login_at=utc_now())

        await self.activity.record(
            ActivityAction.LOGIN,
            entity=updated,
            description=Message(
                "activity.users.login_recorded", name=updated.full_name
            ),
            actor=updated,
        )
        await self.session.commit()
        return updated

    async def verify_email(self, user_id: uuid.UUID) -> User:
        return await self._mark_verified(user_id, "email_verified_at")

    async def verify_phone(self, user_id: uuid.UUID) -> User:
        return await self._mark_verified(user_id, "phone_verified_at")

    async def _mark_verified(self, user_id: uuid.UUID, field: str) -> User:
        user = await self.repository.get_or_raise(user_id)
        previous_status = user.status
        changes: dict[str, object] = {field: utc_now()}

        # A verified contact means the account is no longer merely pending.
        if user.status == UserStatus.PENDING:
            changes["status"] = UserStatus.ACTIVE.value

        updated = await self.repository.update(user, **changes)

        await self.activity.record(
            ActivityAction.VERIFY,
            entity=updated,
            description=Message(
                "activity.users.verified",
                contact=Message(
                    f"labels.identifier_type.{field.removesuffix('_verified_at')}"
                ),
                name=updated.full_name,
            ),
            old_values={"status": previous_status},
            new_values={"status": updated.status, "verified": field},
        )
        await self.session.commit()
        return updated

    # -- Roles ----------------------------------------------------------

    async def assign_roles(
        self,
        user_id: uuid.UUID,
        role_ids: list[uuid.UUID],
        *,
        actor: User | None = None,
    ) -> User:
        """Add roles; a caller (`actor`) may only add roles they could hand out."""
        user = await self.repository.get_or_raise(user_id)
        held = sorted(user.role_slugs)

        await self._assign_validated_roles(user, role_ids, actor)
        await self.session.commit()
        await self.session.refresh(user)

        await self._record_role_change(
            ActivityAction.ROLE_ASSIGN, user, held, "activity.users.roles_granted"
        )
        return user

    async def revoke_roles(self, user_id: uuid.UUID, role_ids: list[uuid.UUID]) -> User:
        user = await self.repository.get_or_raise(user_id)
        held = sorted(user.role_slugs)

        await self.repository.revoke_roles(user.id, role_ids)
        await self.session.commit()
        await self.session.refresh(user)

        await self._record_role_change(
            ActivityAction.ROLE_REVOKE, user, held, "activity.users.roles_revoked"
        )
        return user

    async def replace_roles(
        self,
        user_id: uuid.UUID,
        role_ids: list[uuid.UUID],
        *,
        actor: User | None = None,
    ) -> User:
        """Set the roles; a caller (`actor`) may only add roles they could hand out."""
        user = await self.repository.get_or_raise(user_id)
        held = sorted(user.role_slugs)

        # Checked before the old roles go, so a refusal leaves them in place.
        roles = await self._resolve_roles(role_ids)
        if actor is not None:
            ensure_can_hand_out(actor, self._new_to(user, roles))

        await self.repository.revoke_all_roles(user.id)
        await self.repository.assign_roles(user.id, [role.id for role in roles])
        await self.session.commit()
        await self.session.refresh(user)

        await self._record_role_change(
            ActivityAction.ROLE_ASSIGN, user, held, "activity.users.roles_replaced"
        )
        return user

    async def _record_role_change(
        self, action: ActivityAction, user: User, held: list[str], key: str
    ) -> None:
        """Record what an account may now do, and what it could before.

        Written after the commit and refresh rather than before, because the
        entry has to name the roles the account ended up with - and that is
        only known once the association rows have been written and reloaded.
        A change in authority is the entry an auditor looks for first, so it
        records the whole set on both sides rather than the delta.
        """
        now_held = sorted(user.role_slugs)

        if now_held == held:
            return

        await self.activity.record(
            action,
            entity=user,
            description=Message(
                key,
                user=user.email or user.phone,
                roles=[role_label(role) for role in user.roles]
                or Message("labels.none"),
            ),
            old_values={"roles": held},
            new_values={"roles": now_held},
        )
        await self.session.commit()

    async def _assign_validated_roles(
        self, user: User, role_ids: list[uuid.UUID], actor: User | None
    ) -> None:
        roles = await self._resolve_roles(role_ids)
        if actor is not None:
            ensure_can_hand_out(actor, self._new_to(user, roles))

        await self.repository.assign_roles(user.id, [role.id for role in roles])

    async def _resolve_roles(self, role_ids: list[uuid.UUID]) -> list[Role]:
        """Reject unknown role ids rather than silently granting nothing.

        A deleted role is unknown too: it grants nothing while deleted.
        """
        roles = []
        for role_id in role_ids:
            role = await self.roles.get(role_id)
            if role is None:
                raise BadRequestException(Message("roles.unknown", role=str(role_id)))
            roles.append(role)
        return roles

    @staticmethod
    def _new_to(user: User, roles: list[Role]) -> list[Role]:
        """The roles in `roles` that `user` does not hold yet."""
        held = {role.id for role in user.roles}
        return [role for role in roles if role.id not in held]

    async def _default_role_id(self) -> uuid.UUID:
        """New accounts start as customers unless told otherwise."""
        role = await self.roles.get_by_slug(DEFAULT_SIGNUP_ROLE)
        if role is None:
            raise BadRequestException(
                Message("roles.default_missing", role=DEFAULT_SIGNUP_ROLE.value)
            )
        return role.id

    # -- Social identities ----------------------------------------------

    async def link_social_account(
        self, user_id: uuid.UUID, payload: SocialLogin
    ) -> UserIdentity:
        """Attach a Google or Facebook account to an existing user."""
        user = await self.repository.get_or_raise(user_id)
        provider = _provider_label(payload.provider.value)

        owner = await self.repository.get_by_provider(
            payload.provider.value, payload.provider_user_id
        )
        if owner is not None:
            if owner.id == user.id:
                raise ConflictException(
                    Message("users.identity_already_linked", provider=provider)
                )
            raise ConflictException(
                Message("users.identity_owned_by_other", provider=provider)
            )

        if await self.repository.get_identity(user.id, payload.provider.value):
            raise ConflictException(
                Message("users.identity_provider_taken", provider=provider)
            )

        identity = await self.repository.add_identity(
            user.id,
            payload.provider.value,
            payload.provider_user_id,
            payload.email,
        )

        await self.activity.record(
            ActivityAction.ACCOUNT_LINK,
            entity=user,
            description=Message(
                "activity.users.identity_linked",
                provider=provider,
                user=user.email or user.phone,
            ),
            new_values={
                "provider": payload.provider.value,
                "provider_email": payload.email,
            },
        )
        await self.session.commit()

        # The session keeps objects alive across commits (expire_on_commit is
        # off), so the user's already-loaded `identities` would still show the
        # collection as it was before this link.
        await self.session.refresh(user, attribute_names=["identities"])

        logger.info("Linked %s to user %s", payload.provider.value, user.id)
        return identity

    async def unlink_social_account(self, user_id: uuid.UUID, provider: str) -> None:
        """Remove a social login, refusing to strip the last way in."""
        user = await self.repository.get_or_raise(user_id)

        if provider not in user.linked_providers():
            raise NotFoundException(
                message=Message(
                    "users.identity_not_linked", provider=_provider_label(provider)
                )
            )

        if not user.has_password and len(user.identities) == 1:
            raise BadRequestException(Message("users.identity_last_sign_in"))

        await self.repository.remove_identity(user.id, provider)

        await self.activity.record(
            ActivityAction.ACCOUNT_UNLINK,
            entity=user,
            description=Message(
                "activity.users.identity_unlinked",
                provider=_provider_label(provider),
                user=user.email or user.phone,
            ),
            old_values={"provider": provider},
        )
        await self.session.commit()
        await self.session.refresh(user, attribute_names=["identities"])

    async def resolve_social_login(self, payload: SocialLogin) -> tuple[User, bool]:
        """Find or create the user behind a verified social identity.

        Returns the user and whether the account was newly created. The
        provider is trusted here: verifying the token with Google or Facebook
        happens before this is called.
        """
        if payload.provider not in SOCIAL_PROVIDERS:
            raise BadRequestException(
                Message("users.provider_not_social", provider=payload.provider.value)
            )
        provider = _provider_label(payload.provider.value)

        existing = await self.repository.get_by_provider(
            payload.provider.value, payload.provider_user_id
        )
        if existing is not None:
            return existing, False

        if payload.email:
            by_email = await self.repository.get_by_email(payload.email)
            if by_email is not None:
                if not payload.email_verified:
                    # Linking on an unverified address is account takeover:
                    # anyone can put someone else's address on a profile and
                    # then sign in as them. Refuse, and point at the safe
                    # route - sign in normally, then link from settings.
                    raise ForbiddenException(
                        Message(
                            "users.identity_email_unverified",
                            provider=provider,
                            email=payload.email,
                        )
                    )

                # The provider vouched for the address, so this is the same
                # person - link rather than create a duplicate account.
                await self.repository.add_identity(
                    by_email.id,
                    payload.provider.value,
                    payload.provider_user_id,
                    payload.email,
                )

                await self.activity.record(
                    ActivityAction.ACCOUNT_LINK,
                    entity=by_email,
                    description=Message(
                        "activity.users.identity_matched",
                        provider=provider,
                        user=by_email.email,
                    ),
                    actor=by_email,
                    new_values={
                        "provider": payload.provider.value,
                        "matched_on": "verified_email",
                    },
                )
                await self.session.commit()
                await self.session.refresh(by_email)
                return by_email, False

        if not payload.email:
            raise BadRequestException(
                Message("users.identity_no_email", provider=provider)
            )

        user = await self.repository.create(
            email=payload.email,
            first_name=payload.first_name or payload.email.split("@")[0],
            last_name=payload.last_name,
            avatar_url=payload.avatar_url,
            # No password was set and none is needed, so the account is
            # active rather than pending. The address is marked verified only
            # if the provider actually says so.
            status=UserStatus.ACTIVE.value,
            email_verified_at=utc_now() if payload.email_verified else None,
        )

        await self.repository.add_identity(
            user.id, payload.provider.value, payload.provider_user_id, payload.email
        )
        await self.repository.assign_roles(user.id, [await self._default_role_id()])

        await self.activity.record(
            ActivityAction.CREATE,
            entity=user,
            description=Message(
                "activity.users.created_social", user=user.email, provider=provider
            ),
            # The account creating itself: nobody was signed in when this
            # request arrived, so the new account is named as the actor
            # rather than leaving the entry anonymous.
            actor=user,
            new_values=snapshot(user) | {"provider": payload.provider.value},
        )
        await self.session.commit()
        await self.session.refresh(user)

        logger.info("Created user %s from %s", user.id, payload.provider.value)
        return user, True

    # -- Helpers --------------------------------------------------------

    async def _guard_identifiers(
        self,
        email: str | None,
        phone: str | None,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        if email and await self.repository.email_exists(email, exclude_id=exclude_id):
            raise ConflictException(Message("users.email_taken", email=email))

        if phone and await self.repository.phone_exists(phone, exclude_id=exclude_id):
            raise ConflictException(Message("users.phone_taken", phone=phone))


def _provider_label(provider: str) -> Message:
    """A sign-in provider's name, translated: `labels.auth_provider.google`."""
    return Message(f"labels.auth_provider.{provider}")
