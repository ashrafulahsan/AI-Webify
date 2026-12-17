"""Storing, serving and removing the files attached to a ticket.

Attachments arrive from customers and are handed to other people, so three
rules hold here rather than in the callers, as in bwin:

- **The name on disk is never the client's.** The media module's upload
  service stores every file under a fresh UUID; the client's name is kept
  for display only.
- **The bytes are checked.** The extension must be one the support settings
  allow and one the media module can check (`formats.FORMATS`), and the
  file's first bytes must match it; the size is what arrived, not what the
  header claimed.
- **Nothing serves the files directly.** They live under
  `PRIVATE_UPLOAD_DIR`, and the download route checks the caller's right to
  the ticket on every fetch.
"""

import logging
import os
import uuid
from pathlib import Path, PurePosixPath

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import BYTES_PER_MB
from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.media.constants import MediaType
from app.modules.media.formats import FORMATS
from app.modules.media.services.upload import FileUploadService
from app.modules.media.storage.local import LocalStorageBackend
from app.modules.settings.services.setting import SettingService
from app.modules.support import policy
from app.modules.support.constants import (
    ATTACHMENT_SUBDIRECTORY,
    DEFAULT_ALLOWED_EXTENSIONS,
    DEFAULT_MAX_ATTACHMENTS_PER_TICKET,
    DEFAULT_MAX_UPLOAD_MB,
    SupportSettingKey,
    TicketActivityType,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_attachment import (
    SupportTicketAttachment,
)
from app.modules.support.repositories.history import (
    SupportTicketAttachmentRepository,
    SupportTicketMessageRepository,
)
from app.modules.support.repositories.ticket import SupportTicketRepository
from app.modules.support.services.ticket import SupportTicketService
from app.modules.support.services.timeline import TicketTimeline
from app.modules.support.storage import attachment_store
from app.modules.users.models.user import User
from app.shared.services.activity_log_service import ActivityLogService

logger = logging.getLogger(__name__)

#: Every kind of file the media module can check; the settings narrow it.
ANY_MEDIA_TYPE = tuple(MediaType)


def parse_extensions(raw: str) -> list[str]:
    """`"jpg, .PDF,,"` -> `[".jpg", ".pdf"]`: lower case, with the dot, kept
    to the extensions whose bytes can be checked, sorted."""
    extensions = set()
    for item in raw.split(","):
        extension = item.strip().lower()
        if not extension:
            continue
        if not extension.startswith("."):
            extension = f".{extension}"
        if extension in FORMATS:
            extensions.add(extension)
    return sorted(extensions)


def _size_of(upload: UploadFile) -> int:
    """The bytes that arrived, measured where FastAPI spooled them."""
    upload.file.seek(0, os.SEEK_END)
    size = upload.file.tell()
    upload.file.seek(0)
    return size


class SupportAttachmentService:
    """Checks, stores, serves and removes ticket attachments."""

    def __init__(
        self, session: AsyncSession, store: LocalStorageBackend | None = None
    ) -> None:
        self.session = session
        self.repository = SupportTicketAttachmentRepository(session)
        self.messages = SupportTicketMessageRepository(session)
        self.tickets = SupportTicketRepository(session)
        self.ticket_service = SupportTicketService(session)
        self.settings = SettingService(session)
        self.timeline = TicketTimeline(session)
        self.activity = ActivityLogService(session, ActivityModule.SUPPORT)
        self.store = store or attachment_store()
        self.uploader = FileUploadService(self.store)

    # -- The rules, from the settings table ----------------------------------

    async def max_upload_mb(self) -> int:
        """The largest attachment, in megabytes; at least 1."""
        megabytes = await self.settings.integer(
            SupportSettingKey.MAX_UPLOAD_MB, DEFAULT_MAX_UPLOAD_MB
        )
        return max(megabytes, 1)

    async def max_per_ticket(self) -> int:
        return await self.settings.integer(
            SupportSettingKey.MAX_ATTACHMENTS_PER_TICKET,
            DEFAULT_MAX_ATTACHMENTS_PER_TICKET,
        )

    async def allowed_extensions(self) -> list[str]:
        raw = await self.settings.text(
            SupportSettingKey.ALLOWED_EXTENSIONS, DEFAULT_ALLOWED_EXTENSIONS
        )
        return parse_extensions(raw)

    # -- Upload ---------------------------------------------------------------

    async def upload(
        self,
        ticket_id: uuid.UUID,
        upload: UploadFile,
        *,
        actor: User,
        message_id: uuid.UUID | None = None,
    ) -> SupportTicketAttachment:
        """Check one file, store it and attach it to the ticket.

        The bytes are written before the row, and removed again if anything
        after fails, so no row ever points at a missing file and no failed
        request leaves a file behind.
        """
        ticket = await self.ticket_service.get(ticket_id, actor=actor)
        if not policy.can_attach_to(actor, ticket):
            raise ForbiddenException(Message("support.attachment_not_allowed"))
        if ticket.is_closed:
            raise BadRequestException(Message("support.attachment_closed"))
        if message_id is not None:
            await self._require_reply(ticket, message_id)

        await self._check(ticket, upload)
        inspected = await self.uploader.inspect(upload, accept=ANY_MEDIA_TYPE)
        stored = await self.uploader.store(
            inspected, subdirectory=f"{ATTACHMENT_SUBDIRECTORY}/{ticket.id.hex}"
        )

        try:
            attachment = await self.repository.create(
                ticket_id=ticket.id,
                message_id=message_id,
                file_name=PurePosixPath(stored.storage_key).name,
                original_name=stored.file_name,
                file_path=stored.storage_key,
                file_size=stored.size_bytes,
                mime_type=stored.mime_type,
                uploaded_by=actor.id,
            )
            await self.tickets.bump_counters(ticket, attachments=1)
            await self.timeline.activity(
                ticket,
                TicketActivityType.ATTACHMENT_UPLOADED,
                Message(
                    "support.timeline.attachment_uploaded",
                    user=actor.full_name,
                    file=stored.file_name,
                ),
                actor_id=actor.id,
                metadata={
                    "attachment_id": attachment.id,
                    "file_size": stored.size_bytes,
                },
            )
            await self.activity.record(
                ActivityAction.UPLOAD,
                entity=ticket,
                description=Message(
                    "activity.support.attachment_uploaded",
                    file=stored.file_name,
                    ticket_no=ticket.ticket_no,
                ),
                new_values={
                    "attachment_id": str(attachment.id),
                    "original_name": stored.file_name,
                    "file_size": stored.size_bytes,
                },
            )
            await self.session.commit()
        except BaseException:
            await self.store.delete(stored.storage_key)
            raise
        await self.session.refresh(attachment, attribute_names=["uploader"])
        return attachment

    async def _require_reply(
        self, ticket: SupportTicket, message_id: uuid.UUID
    ) -> None:
        """A file may come with a reply on this ticket: not a system line,
        and not an internal note, whose files the requester would see."""
        message = await self.messages.get_in_ticket(message_id, ticket.id)
        if message is None or message.is_system_message or message.is_internal_note:
            raise ValidationException(
                Message("support.unknown_message", id=str(message_id))
            )

    async def _check(self, ticket: SupportTicket, upload: UploadFile) -> None:
        """The support settings' rules: the type, the size, the count."""
        file_name = self.uploader.clean_file_name(upload.filename)
        extension = PurePosixPath(file_name).suffix.lower()
        allowed = await self.allowed_extensions()
        if extension not in allowed:
            raise ValidationException(
                Message(
                    "support.attachment_type",
                    extension=extension or file_name,
                    allowed=", ".join(allowed),
                )
            )

        limit = await self.max_upload_mb()
        if _size_of(upload) > limit * BYTES_PER_MB:
            raise ValidationException(
                Message("support.attachment_too_large", limit=limit)
            )

        ceiling = await self.max_per_ticket()
        if await self.repository.count_for_ticket(ticket.id) >= ceiling:
            raise BadRequestException(
                Message("support.attachment_limit", limit=ceiling)
            )

    # -- Reading --------------------------------------------------------------

    async def list_for_ticket(
        self, ticket_id: uuid.UUID, *, actor: User
    ) -> list[SupportTicketAttachment]:
        ticket = await self.ticket_service.get(ticket_id, actor=actor)
        return await self.repository.list_for_ticket(ticket.id)

    async def _reachable(
        self, attachment_id: uuid.UUID, actor: User
    ) -> tuple[SupportTicketAttachment, SupportTicket]:
        """An attachment and its ticket, if the caller may see the ticket.

        Out of reach reads as not there, as on every ticket route.
        """
        attachment = await self.repository.get(attachment_id)
        ticket = (
            await self.tickets.get(attachment.ticket_id)
            if attachment is not None
            else None
        )
        if (
            attachment is None
            or ticket is None
            or not policy.can_view_ticket(actor, ticket)
        ):
            raise NotFoundException("support_ticket_attachment")
        return attachment, ticket

    async def open_for_download(
        self, attachment_id: uuid.UUID, *, actor: User
    ) -> tuple[SupportTicketAttachment, Path]:
        attachment, _ = await self._reachable(attachment_id, actor)
        path = self.store.path(attachment.file_path)
        if not path.is_file():
            raise NotFoundException(message=Message("support.attachment_file_missing"))
        return attachment, path

    # -- Removing -------------------------------------------------------------

    async def delete(self, attachment_id: uuid.UUID, *, actor: User) -> None:
        """Remove an attachment: the row is kept, deleted, so the ticket's
        history still shows a file came and went; the bytes go, after the
        commit, since "remove this file" has to mean it."""
        attachment, ticket = await self._reachable(attachment_id, actor)
        if not policy.can_remove_attachment(actor, ticket, attachment.uploaded_by):
            raise ForbiddenException(Message("support.attachment_remove_not_allowed"))

        await self.repository.soft_delete(attachment)
        await self.tickets.bump_counters(ticket, attachments=-1)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=ticket,
            description=Message(
                "activity.support.attachment_removed",
                file=attachment.original_name,
                ticket_no=ticket.ticket_no,
            ),
            old_values={
                "attachment_id": str(attachment.id),
                "original_name": attachment.original_name,
            },
        )
        await self.session.commit()

        try:
            await self.store.delete(attachment.file_path)
        except OSError:  # pragma: no cover - best effort, as the media module
            logger.warning("Could not remove %s", attachment.file_path, exc_info=True)
