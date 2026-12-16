"""Choosing library files for another record: a category's image, a gallery's items.

The route doing the choosing is guarded by its own module's permission
(`category.update`, `gallery.update`), and that is not enough: picking a file
is reading the library. So the picker asks for `media.view` itself, at the
scope the caller holds it - with `own`, only the files they uploaded can be
chosen. A file out of reach reads as missing, as it would in the library.

The check is made here rather than by a route guard on purpose. A guard on
`media.view` would narrow every library query of the request, including the
files a gallery already holds from other people, which must keep showing.
"""

import uuid
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, ForbiddenException
from app.core.i18n import Message
from app.modules.media.constants import MAX_BATCH_UPLOAD, MediaType, media_type_label
from app.modules.media.formats import FORMATS
from app.modules.media.labels import media_title
from app.modules.media.models.media_file import MediaFile
from app.modules.media.permissions import MediaPermission
from app.modules.media.schemas.picker import MediaKindRules, MediaPickerOptions
from app.modules.media.scopes import MEDIA_SCOPE
from app.modules.media.services.upload import size_limit_mb
from app.modules.permissions.constants import DataScope
from app.shared.access.enforcement import unscoped
from app.shared.access.scopes import scope_condition

if TYPE_CHECKING:
    from app.modules.users.models.user import User


class MediaPicker:
    """Resolves the ids a caller chose into files they may use."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def pick(
        self,
        ids: Sequence[uuid.UUID],
        *,
        actor: "User | None",
        accept: Collection[MediaType] | None = None,
    ) -> list[MediaFile]:
        """The files `ids` name, in that order.

        Refuses a caller without `media.view`, an id that names no live file
        within their reach, and a file of a kind `accept` leaves out. With no
        `actor` - the seed, a script - every live file is in reach.
        """
        if not ids:
            return []

        statement = select(MediaFile).where(
            MediaFile.id.in_(ids), MediaFile.deleted_at.is_(None)
        )
        if actor is not None:
            scope = actor.permission_scopes.get(MediaPermission.VIEW)
            if scope is None:
                raise ForbiddenException(
                    Message(
                        "auth.permission_required",
                        permission=MediaPermission.VIEW.value,
                    )
                )
            condition = scope_condition(MEDIA_SCOPE, scope, actor.id)
            if condition is not None:
                statement = statement.where(condition)

        # The scope is applied above, by hand; the request's own scopes on
        # the library, if any, are not this question's.
        with unscoped():
            found = {
                media.id: media
                for media in (await self.session.execute(statement)).scalars()
            }

        for media_id in ids:
            if media_id not in found:
                raise BadRequestException(Message("media.unknown", id=str(media_id)))

        chosen = [found[media_id] for media_id in ids]
        if accept is not None:
            for media in chosen:
                if media.media_type not in accept:
                    raise BadRequestException(
                        Message(
                            "media.wrong_type",
                            file=media_title(media),
                            type=media_type_label(media.media_type),
                            expected=[
                                media_type_label(kind) for kind in sorted(accept)
                            ],
                        )
                    )
        return chosen

    async def pick_one(
        self,
        media_id: uuid.UUID,
        *,
        actor: "User | None",
        accept: Collection[MediaType] | None = None,
    ) -> MediaFile:
        (media,) = await self.pick([media_id], actor=actor, accept=accept)
        return media


def kinds_in_order(accept: Collection[MediaType] | None) -> list[MediaType]:
    """The kinds `accept` names, once each, images first; every kind for none."""
    chosen = set(accept or MediaType)
    return [kind for kind in MediaType if kind in chosen]


def picker_options(
    actor: "User", accept: Collection[MediaType] | None = None
) -> MediaPickerOptions:
    """What the picker may offer `actor` for a field taking the kinds `accept`.

    `actor` holds `media.view`: the route that asks is guarded by it.
    """
    kinds = []
    for kind in kinds_in_order(accept):
        formats = [fmt for fmt in FORMATS.values() if fmt.media_type is kind]
        kinds.append(
            MediaKindRules(
                media_type=kind,
                label=media_type_label(kind).render(),
                extensions=sorted(fmt.extension for fmt in formats),
                mime_types=sorted({fmt.mime_type for fmt in formats}),
                max_size_mb=size_limit_mb(kind),
            )
        )

    extensions = [extension for rules in kinds for extension in rules.extensions]
    mime_types = sorted({mime for rules in kinds for mime in rules.mime_types})
    reach = DataScope(actor.permission_scopes[MediaPermission.VIEW])
    return MediaPickerOptions(
        can_upload=MediaPermission.CREATE in actor.permission_scopes,
        reach=reach,
        reach_label=Message(f"labels.data_scope.{reach.value}").render(),
        kinds=kinds,
        input_accept=",".join([*extensions, *mime_types]),
        max_batch_upload=MAX_BATCH_UPLOAD,
    )
