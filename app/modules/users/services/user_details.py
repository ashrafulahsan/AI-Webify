"""Business logic for extended user details."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictException, NotFoundException
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.users.models.user_details import UserDetails
from app.modules.users.repositories.user import UserRepository
from app.modules.users.repositories.user_details import UserDetailsRepository
from app.modules.users.schemas.user_details import (
    UserDetailsCreate,
    UserDetailsUpdate,
)
from app.shared.services.activity_log_service import ActivityLogService, snapshot


class UserDetailsService:
    """Coordinates the one-to-one user details resource."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = UserDetailsRepository(session)
        self.users = UserRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.USERS)

    async def get(self, user_id: uuid.UUID) -> UserDetails:
        await self.users.get_or_raise(user_id)
        details = await self.repository.get_by_user_id(user_id)
        if details is None:
            raise NotFoundException("user_details")
        return details

    async def get_optional(self, user_id: uuid.UUID) -> UserDetails | None:
        """`None` rather than a 404 - for the self-service endpoint, where
        having nothing filled in yet is the normal state for a new account,
        not an error."""
        return await self.repository.get_by_user_id(user_id)

    async def create(
        self, user_id: uuid.UUID, payload: UserDetailsCreate
    ) -> UserDetails:
        user = await self.users.get_or_raise(user_id)
        if await self.repository.get_by_user_id(user_id) is not None:
            raise ConflictException(Message("users.details_exist"))

        details = await self.repository.create(user_id=user_id, **payload.model_dump())
        await self.activity.record(
            ActivityAction.CREATE,
            entity=details,
            description=Message("activity.users.details_created", name=user.full_name),
            new_values=snapshot(details),
        )
        await self.session.commit()
        return details

    async def update(
        self, user_id: uuid.UUID, payload: UserDetailsUpdate
    ) -> UserDetails:
        details = await self.get(user_id)
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            return details

        before = snapshot(details, fields=changes.keys())
        updated = await self.repository.update(details, **changes)
        after = snapshot(updated, fields=changes.keys())
        if before != after:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.users.details_updated", user_id=str(user_id)
                ),
                old_values=before,
                new_values=after,
            )
        await self.session.commit()
        return updated

    async def upsert(
        self, user_id: uuid.UUID, payload: UserDetailsUpdate
    ) -> UserDetails:
        """Create-or-update - the self-service endpoint's caller should not
        have to know whether they have filled this in before."""
        if await self.repository.get_by_user_id(user_id) is None:
            create_payload = UserDetailsCreate(**payload.model_dump(exclude_unset=True))
            return await self.create(user_id, create_payload)
        return await self.update(user_id, payload)

    async def delete(self, user_id: uuid.UUID) -> None:
        details = await self.get(user_id)
        before = snapshot(details)
        await self.repository.delete(details)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=details,
            description=Message("activity.users.details_deleted", user_id=str(user_id)),
            old_values=before,
        )
        await self.session.commit()
