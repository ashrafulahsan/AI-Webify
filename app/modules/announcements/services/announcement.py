"""Business logic for announcements: managing them, and what the website shows.

Ported from bwin's `AnnouncementService`. What changed on the way:

- **Text is translated.** The title, content and button text are written in
  the request language under `labels.announcement.<id hex>.*`; the row's
  columns hold the default language and change only when the edit is made
  in it - or when they are empty, so that text first written in another
  language still shows. Emptying a field empties it in every language: no
  content, or no button, is the announcement's shape, not its wording.
- **The image is a library file** (`image_media_id`), chosen with the media
  picker or uploaded into the library, rather than bwin's `image` path. The
  file stays in the library when the announcement lets go of it.
- **Links are checked**: a button or image link must be a path or a web,
  mail or phone address, as a menu item's.
- **Every message is translated**, refusals and activity entries included.
"""

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import ConflictException, ValidationException
from app.core.i18n import Message, get_current_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.announcements.constants import (
    ANNOUNCEMENT_SEARCH_FIELDS,
    LABEL_FIELDS,
    AnnouncementContentType,
    AnnouncementPlacement,
    announcement_label_key,
)
from app.modules.announcements.labels import announcement_label, announcement_text
from app.modules.announcements.models.announcement import (
    Announcement,
    AnnouncementRole,
)
from app.modules.announcements.repositories.announcement import (
    AnnouncementRepository,
)
from app.modules.announcements.schemas.announcement import (
    AnnouncementCreate,
    AnnouncementUpdate,
)
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.roles.models.role import Role
from app.modules.roles.repositories.role import RoleRepository
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.schemas.response import ErrorDetail
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

if TYPE_CHECKING:
    from app.modules.users.models.user import User

#: What an announcement's image may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})

#: Columns written straight from the payload; `role_ids` is handled apart.
COLUMNS = (
    "title",
    "placement",
    "content_type",
    "content",
    "image_media_id",
    "image_link",
    "button_text",
    "button_link",
    "is_dismissible",
    "for_guests",
    "is_active",
)

#: Fields an update may not empty: an explicit null leaves them alone.
NOT_NULL_FIELDS = (
    "title",
    "placement",
    "content_type",
    "is_dismissible",
    "for_guests",
    "is_active",
)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _problem(field: str, message: Message) -> ErrorDetail:
    return ErrorDetail(field=field, message=message.render(), type="announcement")


def check_announcement(values: dict[str, Any], roles: list[Role]) -> None:
    """Check the announcement as it would be after the write.

    What it shows is required only once it is active: an `image`
    announcement is saved first and has its image uploaded afterwards.
    Every problem is reported at once, each against its field.
    """
    problems: list[ErrorDetail] = []
    if not values["for_guests"] and not roles:
        problems.append(
            _problem("role_ids", Message("announcements.audience_required"))
        )
    if values["button_text"] and not values["button_link"]:
        problems.append(
            _problem("button_link", Message("announcements.button_link_required"))
        )
    if values["button_link"] and not values["button_text"]:
        problems.append(
            _problem("button_text", Message("announcements.button_text_required"))
        )
    if values["is_active"]:
        content_type = values["content_type"]
        if content_type == AnnouncementContentType.TEXT and not values["content"]:
            problems.append(
                _problem("content", Message("announcements.content_required"))
            )
        if content_type == AnnouncementContentType.IMAGE and not (
            values["image_media_id"]
        ):
            problems.append(
                _problem("image_media_id", Message("announcements.image_required"))
            )
    if problems:
        raise ValidationException(Message("announcements.invalid"), errors=problems)


class AnnouncementService:
    """Manages announcements and answers what the website shows. Every
    method that writes commits."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = AnnouncementRepository(session)
        self.roles = RoleRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.ANNOUNCEMENTS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, announcement_id: uuid.UUID) -> Announcement:
        return await self.repository.get_or_raise(announcement_id)

    async def list_announcements(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        placement: AnnouncementPlacement | None = None,
        content_type: AnnouncementContentType | None = None,
        is_active: bool | None = None,
        for_guests: bool | None = None,
        include_deleted: bool = False,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Announcement], int]:
        """One page of announcements, newest first unless `sort_by` says
        otherwise."""
        filters: list[Filter] = []
        if placement is not None:
            filters.append(Filter.eq("placement", placement.value))
        if content_type is not None:
            filters.append(Filter.eq("content_type", content_type.value))
        if is_active is not None:
            filters.append(Filter.eq("is_active", is_active))
        if for_guests is not None:
            filters.append(Filter.eq("for_guests", for_guests))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=ANNOUNCEMENT_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
            include_deleted=include_deleted,
        )

    async def current_for(self, user: "User | None") -> dict[str, Announcement]:
        """The announcement to show this caller in each placement.

        A visitor who is not signed in gets the ones marked `for_guests`; a
        signed-in account gets the ones addressed to a role it holds, and
        never the guest ones. Someone holding several roles can match more
        than one per placement: their highest role wins, then the latest
        activation.
        """
        if user is None:
            levels: dict[uuid.UUID, int] = {}
            candidates = await self.repository.active_for(for_guests=True, role_ids=[])
        else:
            levels = {role.id: role.level for role in user.roles}
            candidates = await self.repository.active_for(
                for_guests=False, role_ids=levels
            )

        def rank(announcement: Announcement) -> tuple[int, Any]:
            matched = [levels[i] for i in announcement.role_ids if i in levels]
            return (
                max(matched, default=-1),
                announcement.activated_at or announcement.updated_at,
            )

        # Ascending, so the best match is the last one written to its slot.
        return {item.placement: item for item in sorted(candidates, key=rank)}

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: AnnouncementCreate, *, actor: "User | None" = None
    ) -> Announcement:
        values = {field: _enum_value(getattr(payload, field)) for field in COLUMNS}
        roles = await self._load_roles(payload.role_ids)
        if payload.image_media_id is not None:
            await self.picker.pick_one(
                payload.image_media_id, actor=actor, accept=IMAGE_TYPES
            )
        check_announcement(values, roles)
        if values["is_active"]:
            values["activated_at"] = utc_now()

        announcement = await self.repository.create(
            **values,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
            audience_roles=[AnnouncementRole(role_id=r.id, role=r) for r in roles],
        )
        if announcement.is_active:
            await self._replace_active(announcement, roles)
        # Keyed by id, which the flush in `create` has just assigned.
        await self.labels.write(
            get_current_language(),
            {
                announcement_label_key(announcement.id, field): values[field]
                for field in LABEL_FIELDS
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=announcement,
            description=Message(
                "activity.announcements.created",
                announcement=announcement_label(announcement),
            ),
            new_values={
                **snapshot(announcement),
                "role_ids": [str(role.id) for role in roles],
            },
        )
        await self.session.commit()
        self.labels.publish()
        return await self.repository.reload(announcement.id)

    async def update(
        self,
        announcement_id: uuid.UUID,
        payload: AnnouncementUpdate,
        *,
        actor: "User | None" = None,
    ) -> Announcement:
        """Change an announcement. A field sent as it already reads is no
        change, and an update that changes nothing writes and logs nothing.
        """
        announcement = await self.get(announcement_id)
        changes = payload.model_dump(exclude_unset=True)
        for field in (*NOT_NULL_FIELDS, "role_ids"):
            if field in changes and changes[field] is None:
                changes.pop(field)
        role_ids = changes.pop("role_ids", None)

        language = get_current_language()
        texts = {
            field: value
            for field in LABEL_FIELDS
            if field in changes
            and (value := changes.pop(field)) != announcement_text(announcement, field)
        }
        changes = {
            field: value
            for field, value in ((f, _enum_value(v)) for f, v in changes.items())
            if value != getattr(announcement, field)
        }

        current_roles = announcement.roles
        roles = await self._load_roles(role_ids) if role_ids is not None else None
        roles_changed = roles is not None and {r.id for r in roles} != {
            r.id for r in current_roles
        }
        if not changes and not texts and not roles_changed:
            return await self.repository.reload(announcement.id)
        audience = roles if roles is not None else current_roles

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only, unless the column is
        # empty. Emptying a field empties it everywhere.
        columns = dict(changes)
        written: dict[str, str] = {}
        emptied: list[str] = []
        for field, value in texts.items():
            if value is None:
                columns[field] = None
                emptied.append(field)
                continue
            written[field] = value
            if language is DEFAULT_LANGUAGE or getattr(announcement, field) is None:
                columns[field] = value

        merged = {field: getattr(announcement, field) for field in COLUMNS}
        merged.update(columns)
        merged.update(written)
        if changes.get("image_media_id") is not None:
            await self.picker.pick_one(
                changes["image_media_id"], actor=actor, accept=IMAGE_TYPES
            )
        check_announcement(merged, audience)

        logged = set(changes) | set(texts)
        before = snapshot(announcement, fields=changes.keys())
        before.update({f: announcement_text(announcement, f) for f in texts})
        if merged["is_active"] and not announcement.is_active:
            columns["activated_at"] = utc_now()
        if roles_changed:
            self._set_roles(announcement, audience)

        updated = await self.repository.update(
            announcement, **columns, updated_by=_actor_id(actor)
        )
        if updated.is_active:
            # Also when it was already on: a new placement or audience can
            # overlap an announcement the old one did not.
            await self._replace_active(updated, audience)
        if written:
            await self.labels.write(
                language,
                {
                    announcement_label_key(updated.id, field): value
                    for field, value in written.items()
                },
            )
        for field in emptied:
            await self.labels.remove_prefix(announcement_label_key(updated.id, field))

        after = snapshot(updated, fields=changes.keys())
        after.update(texts)
        old_values, new_values = diff(
            {k: v for k, v in before.items() if k in logged},
            {k: v for k, v in after.items() if k in logged},
        )
        if roles_changed:
            old_values["role_ids"] = sorted(str(r.id) for r in current_roles)
            new_values["role_ids"] = sorted(str(r.id) for r in audience)
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.announcements.updated",
                announcement=announcement_label(updated),
            ),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        self.labels.publish()
        return await self.repository.reload(updated.id)

    async def activate(
        self, announcement_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Announcement:
        """Switch an announcement on; it takes its placement from whatever
        held it for any of the same audience."""
        announcement = await self.get(announcement_id)
        if announcement.is_active:
            raise ConflictException(
                Message(
                    "announcements.already_active",
                    announcement=announcement_text(announcement, "title"),
                )
            )
        roles = announcement.roles
        values = {f: getattr(announcement, f) for f in COLUMNS} | {"is_active": True}
        check_announcement(values, roles)

        updated = await self.repository.update(
            announcement,
            is_active=True,
            activated_at=utc_now(),
            updated_by=_actor_id(actor),
        )
        await self._replace_active(updated, roles)
        await self.activity.record(
            ActivityAction.PUBLISH,
            entity=updated,
            description=Message(
                "activity.announcements.activated",
                announcement=announcement_label(updated),
            ),
            old_values={"is_active": False},
            new_values={"is_active": True},
        )
        await self.session.commit()
        return await self.repository.reload(updated.id)

    async def deactivate(
        self, announcement_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Announcement:
        announcement = await self.get(announcement_id)
        if not announcement.is_active:
            raise ConflictException(
                Message(
                    "announcements.not_active",
                    announcement=announcement_text(announcement, "title"),
                )
            )

        updated = await self.repository.update(
            announcement, is_active=False, updated_by=_actor_id(actor)
        )
        await self.activity.record(
            ActivityAction.UNPUBLISH,
            entity=updated,
            description=Message(
                "activity.announcements.deactivated",
                announcement=announcement_label(updated),
            ),
            old_values={"is_active": True},
            new_values={"is_active": False},
        )
        await self.session.commit()
        return await self.repository.reload(updated.id)

    # -- The image ------------------------------------------------------

    async def set_image(
        self,
        announcement_id: uuid.UUID,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> Announcement:
        """Upload an image into the media library and make it the
        announcement's.

        The file and the announcement are saved together: if either fails,
        neither changes, and the stored file is removed again. The image it
        replaces stays in the library.
        """
        announcement = await self.get(announcement_id)
        previous = announcement.image_media_id
        media = MediaService(self.session, storage)

        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            updated = await self.repository.update(
                announcement, image_media_id=image.id, updated_by=_actor_id(actor)
            )
            await self._record_image(updated, previous)
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return await self.repository.reload(updated.id)

    async def choose_image(
        self,
        announcement_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Announcement:
        """Make an image already in the library the announcement's.

        Choosing the one it already has changes nothing.
        """
        announcement = await self.get(announcement_id)
        if announcement.image_media_id == media_id:
            return await self.repository.reload(announcement.id)

        image = await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
        previous = announcement.image_media_id
        updated = await self.repository.update(
            announcement, image_media_id=image.id, updated_by=_actor_id(actor)
        )
        await self._record_image(updated, previous)
        await self.session.commit()
        return await self.repository.reload(updated.id)

    async def clear_image(
        self, announcement_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Announcement:
        """Take the image away; the file stays in the library. Refused while
        the announcement is active and the image is what it shows."""
        announcement = await self.get(announcement_id)
        if announcement.image_media_id is None:
            return await self.repository.reload(announcement.id)
        if (
            announcement.is_active
            and announcement.content_type == AnnouncementContentType.IMAGE
        ):
            raise ConflictException(
                Message(
                    "announcements.image_in_use",
                    announcement=announcement_text(announcement, "title"),
                )
            )

        previous = announcement.image_media_id
        updated = await self.repository.update(
            announcement, image_media_id=None, updated_by=_actor_id(actor)
        )
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.announcements.image_removed",
                announcement=announcement_label(updated),
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": None},
        )
        await self.session.commit()
        return await self.repository.reload(updated.id)

    # -- Delete and restore ---------------------------------------------

    async def delete(
        self, announcement_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """A soft delete. Its labels stay, for a restore."""
        announcement = await self.get(announcement_id)
        before = snapshot(announcement)
        # Switched off as it goes, so restoring it later cannot put a second
        # active announcement in front of an audience.
        announcement.is_active = False
        announcement.updated_by = _actor_id(actor)
        await self.repository.soft_delete(announcement)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=announcement,
            description=Message(
                "activity.announcements.deleted",
                announcement=announcement_label(announcement),
            ),
            old_values=before,
        )
        await self.session.commit()

    async def restore(
        self, announcement_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Announcement:
        """Undo a delete. It comes back switched off."""
        announcement = await self.repository.get_or_raise(
            announcement_id, include_deleted=True
        )
        # While it was deleted nothing kept its image in use, so the file may
        # have gone to the trash; a live announcement must not show it.
        image = announcement.image_media
        if image is not None and image.deleted_at is not None:
            announcement.image_media_id = None
        announcement.updated_by = _actor_id(actor)
        restored = await self.repository.restore(announcement)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.announcements.restored",
                announcement=announcement_label(restored),
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return await self.repository.reload(restored.id)

    # -- Helpers --------------------------------------------------------

    async def _load_roles(self, role_ids: list[uuid.UUID]) -> list[Role]:
        """The live roles named, in the order given; refuses unknown ones."""
        if not role_ids:
            return []
        unique = list(dict.fromkeys(role_ids))
        found = {
            role.id: role
            for role in await self.roles.list(filters=[Filter.in_("id", unique)])
        }
        missing = [index for index, rid in enumerate(unique) if rid not in found]
        if missing:
            ids = ", ".join(str(unique[index]) for index in missing)
            raise ValidationException(
                Message("announcements.unknown_roles", ids=ids),
                errors=[
                    _problem(
                        f"role_ids.{index}",
                        Message("announcements.unknown_role", id=str(unique[index])),
                    )
                    for index in missing
                ],
            )
        return [found[rid] for rid in unique]

    async def _replace_active(
        self, announcement: Announcement, roles: list[Role]
    ) -> None:
        """Switch off the active announcements this one now overlaps.

        An audience sees one announcement per placement, and the one being
        activated is the one an administrator just asked for - so it takes
        the placement, and whatever held it for any of the same audience
        steps down, whole, even where the two only partly overlap.
        """
        await self.repository.lock_placement(announcement.placement)
        replaced = await self.repository.active_overlapping(
            announcement.placement,
            for_guests=announcement.for_guests,
            role_ids=[role.id for role in roles],
            exclude_id=announcement.id,
        )
        for other in replaced:
            await self.repository.update(other, is_active=False)
            await self.activity.record(
                ActivityAction.UNPUBLISH,
                entity=other,
                description=Message(
                    "activity.announcements.replaced",
                    announcement=announcement_label(other),
                    replacement=announcement_label(announcement),
                ),
                old_values={"is_active": True},
                new_values={"is_active": False},
            )

    async def _record_image(
        self, announcement: Announcement, previous: uuid.UUID | None
    ) -> None:
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=announcement,
            description=Message(
                "activity.announcements.image_updated",
                announcement=announcement_label(announcement),
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": _str(announcement.image_media_id)},
        )

    @staticmethod
    def _set_roles(announcement: Announcement, roles: list[Role]) -> None:
        """Make the audience exactly `roles`, keeping the rows already there."""
        wanted = {role.id for role in roles}
        announcement.audience_roles[:] = [
            item for item in announcement.audience_roles if item.role_id in wanted
        ]
        kept = {item.role_id for item in announcement.audience_roles}
        announcement.audience_roles.extend(
            AnnouncementRole(role_id=role.id, role=role)
            for role in roles
            if role.id not in kept
        )
