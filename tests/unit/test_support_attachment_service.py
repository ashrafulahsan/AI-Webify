"""Ticket attachments, the desk's dashboard and the CSV export.

Attachments are checked against the support settings (type, size, count)
and then by their first bytes; the bytes go under a private folder, never
under the client's name, and are removed again when the database writes
fail. A file whose ticket is out of reach is not there.
"""

import csv
import io
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import UploadFile

from app.core.constants import BYTES_PER_MB
from app.core.exceptions import (
    BadRequestException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.media.storage.local import LocalStorageBackend
from app.modules.permissions.constants import DataScope
from app.modules.support.constants import (
    ATTACHMENT_SUBDIRECTORY,
    DEFAULT_ALLOWED_EXTENSIONS,
    SupportSettingKey,
    TicketActivityType,
    TicketStatus,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_attachment import (
    SupportTicketAttachment,
)
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.policy import TicketScope
from app.modules.support.services.attachment import (
    SupportAttachmentService,
    parse_extensions,
)
from app.modules.support.services.export import (
    COLUMNS,
    SupportExportService,
    safe_cell,
)
from app.modules.support.services.stats import SupportStatsService, hours
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message
from tests.unit.media_samples import png

OWN = DataScope.OWN

CUSTOMER = make_user(
    make_role(
        "customer",
        level=10,
        grants={"ticket.view": OWN, "ticket.create": OWN, "ticket.reply": OWN},
    )
)
READER = make_user(make_role("reader", level=10, grants={"ticket.view": OWN}))
DESK = make_user(
    make_role("support", level=60, grants=["ticket.view", "ticket.view_all"])
)
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"


def make_ticket(**values) -> SupportTicket:
    return SupportTicket(
        id=values.pop("id", uuid.uuid4()),
        ticket_no=values.pop("ticket_no", "TKT-2026-000001"),
        subject=values.pop("subject", "Invoice is wrong"),
        description="It charges twice.",
        requester_id=values.pop("requester_id", CUSTOMER.id),
        status=values.pop("status", TicketStatus.OPEN.value),
        priority=values.pop("priority", "medium"),
        source=values.pop("source", "web"),
        is_escalated=values.pop("is_escalated", False),
        total_replies=values.pop("total_replies", 0),
        attachment_count=values.pop("attachment_count", 0),
        **values,
    )


def upload_of(name: str | None, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


def stored_files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


# -- The allowed types -------------------------------------------------------


def test_extensions_are_normalized() -> None:
    assert parse_extensions(" PDF, .Png,,jpg ") == [".jpg", ".pdf", ".png"]


def test_extensions_whose_bytes_cannot_be_checked_are_dropped() -> None:
    """bwin allowed `.zip` and `.log`; the media module checks neither."""
    assert parse_extensions(".zip,.log,.exe,.pdf") == [".pdf"]


def test_the_default_types_are_all_checkable() -> None:
    defaults = [item.strip() for item in DEFAULT_ALLOWED_EXTENSIONS.split(",")]

    assert parse_extensions(DEFAULT_ALLOWED_EXTENSIONS) == sorted(defaults)


# -- Upload ------------------------------------------------------------------


@pytest.fixture
def stored() -> dict[str, object]:
    return {}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def service(stored, root) -> SupportAttachmentService:
    service = SupportAttachmentService(
        AsyncMock(), store=LocalStorageBackend(base_dir=root)
    )
    service.repository = AsyncMock()
    service.messages = AsyncMock()
    service.tickets = AsyncMock()
    service.ticket_service = AsyncMock()
    service.timeline = AsyncMock()
    service.activity = AsyncMock()
    service.settings = MagicMock()
    service.settings.integer = AsyncMock(
        side_effect=lambda key, default: stored.get(key, default)
    )
    service.settings.text = AsyncMock(
        side_effect=lambda key, default: stored.get(key, default)
    )
    service.repository.count_for_ticket.return_value = 0
    service.repository.create.side_effect = lambda **values: SupportTicketAttachment(
        id=uuid.uuid4(), **values
    )
    return service


def reaching(service, ticket: SupportTicket) -> SupportTicket:
    service.ticket_service.get.return_value = ticket
    return ticket


async def test_a_file_is_stored_privately_under_a_fresh_name(service, root) -> None:
    ticket = reaching(service, make_ticket())

    attachment = await service.upload(
        ticket.id, upload_of("../../invoice.pdf", PDF), actor=CUSTOMER
    )

    assert attachment.original_name == "invoice.pdf"
    assert attachment.file_path.startswith(
        f"{ATTACHMENT_SUBDIRECTORY}/{ticket.id.hex}/"
    )
    assert attachment.file_name != "invoice.pdf"
    assert attachment.file_size == len(PDF)
    assert attachment.mime_type == "application/pdf"
    assert attachment.uploaded_by == CUSTOMER.id
    assert (root / attachment.file_path).read_bytes() == PDF
    service.tickets.bump_counters.assert_awaited_once_with(ticket, attachments=1)
    assert (
        service.timeline.activity.await_args.args[1]
        is TicketActivityType.ATTACHMENT_UPLOADED
    )
    assert service.activity.record.await_args.args[0] is ActivityAction.UPLOAD
    service.session.commit.assert_awaited_once()


async def test_the_desk_attaches_an_image(service) -> None:
    ticket = reaching(service, make_ticket(requester_id=uuid.uuid4()))

    attachment = await service.upload(
        ticket.id, upload_of("screen.png", png(4, 4)), actor=DESK
    )

    assert attachment.mime_type == "image/png"


async def test_a_reader_without_the_reply_permission_attaches_nothing(
    service,
) -> None:
    ticket = reaching(service, make_ticket(requester_id=READER.id))

    with raises_message(ForbiddenException, "support.attachment_not_allowed"):
        await service.upload(ticket.id, upload_of("a.pdf", PDF), actor=READER)


async def test_a_closed_ticket_takes_no_file(service) -> None:
    ticket = reaching(service, make_ticket(status="closed"))

    with raises_message(BadRequestException, "support.attachment_closed"):
        await service.upload(ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER)


@pytest.mark.parametrize(
    "message",
    [
        None,
        SupportTicketMessage(is_system_message=True, is_internal_note=False),
        # Its files would reach the requester.
        SupportTicketMessage(is_system_message=False, is_internal_note=True),
    ],
)
async def test_a_file_comes_only_with_a_reply_on_the_ticket(service, message) -> None:
    ticket = reaching(service, make_ticket())
    service.messages.get_in_ticket.return_value = message

    with raises_message(ValidationException, "support.unknown_message"):
        await service.upload(
            ticket.id,
            upload_of("a.pdf", PDF),
            actor=CUSTOMER,
            message_id=uuid.uuid4(),
        )


async def test_a_file_may_come_with_a_reply(service) -> None:
    ticket = reaching(service, make_ticket())
    message_id = uuid.uuid4()
    service.messages.get_in_ticket.return_value = SupportTicketMessage(
        id=message_id, is_system_message=False, is_internal_note=False
    )

    attachment = await service.upload(
        ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER, message_id=message_id
    )

    assert attachment.message_id == message_id


async def test_a_type_the_settings_do_not_allow_is_refused(service, stored) -> None:
    stored[SupportSettingKey.ALLOWED_EXTENSIONS] = ".pdf"
    ticket = reaching(service, make_ticket())

    with raises_message(ValidationException, "support.attachment_type"):
        await service.upload(ticket.id, upload_of("a.png", png(2, 2)), actor=CUSTOMER)


async def test_a_file_without_an_extension_is_refused(service) -> None:
    ticket = reaching(service, make_ticket())

    with raises_message(ValidationException, "support.attachment_type"):
        await service.upload(ticket.id, upload_of("README", b"text"), actor=CUSTOMER)


async def test_bytes_that_do_not_match_the_extension_are_refused(service, root) -> None:
    ticket = reaching(service, make_ticket())

    with pytest.raises(ValidationException):
        await service.upload(ticket.id, upload_of("a.pdf", png(2, 2)), actor=CUSTOMER)

    assert stored_files(root) == []


async def test_a_file_over_the_size_limit_is_refused(service, stored) -> None:
    stored[SupportSettingKey.MAX_UPLOAD_MB] = 1
    ticket = reaching(service, make_ticket())
    large = PDF + b"0" * BYTES_PER_MB

    with raises_message(ValidationException, "support.attachment_too_large"):
        await service.upload(ticket.id, upload_of("a.pdf", large), actor=CUSTOMER)


async def test_the_size_limit_is_at_least_a_megabyte(service, stored) -> None:
    stored[SupportSettingKey.MAX_UPLOAD_MB] = 0

    assert await service.max_upload_mb() == 1


async def test_a_full_ticket_takes_no_more_files(service, stored) -> None:
    stored[SupportSettingKey.MAX_ATTACHMENTS_PER_TICKET] = 2
    service.repository.count_for_ticket.return_value = 2
    ticket = reaching(service, make_ticket())

    with raises_message(BadRequestException, "support.attachment_limit"):
        await service.upload(ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER)


async def test_a_failed_write_leaves_no_file_behind(service, root) -> None:
    ticket = reaching(service, make_ticket())
    service.activity.record.side_effect = RuntimeError("database gone")

    with pytest.raises(RuntimeError):
        await service.upload(ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER)

    assert stored_files(root) == []
    service.session.commit.assert_not_awaited()


# -- Reading and removing ----------------------------------------------------


async def test_a_file_on_a_ticket_out_of_reach_is_not_there(service) -> None:
    service.repository.get.return_value = SupportTicketAttachment(
        id=uuid.uuid4(), ticket_id=uuid.uuid4(), file_path="x/y.pdf"
    )
    service.tickets.get.return_value = make_ticket(requester_id=uuid.uuid4())

    with pytest.raises(NotFoundException):
        await service.open_for_download(uuid.uuid4(), actor=CUSTOMER)


async def test_a_missing_attachment_is_not_there(service) -> None:
    service.repository.get.return_value = None

    with pytest.raises(NotFoundException):
        await service.open_for_download(uuid.uuid4(), actor=DESK)


async def test_a_file_gone_from_disk_is_reported(service) -> None:
    service.repository.get.return_value = SupportTicketAttachment(
        id=uuid.uuid4(), ticket_id=uuid.uuid4(), file_path="support_tickets/a/b.pdf"
    )
    service.tickets.get.return_value = make_ticket()

    with raises_message(NotFoundException, "support.attachment_file_missing"):
        await service.open_for_download(uuid.uuid4(), actor=CUSTOMER)


async def test_a_reachable_file_is_served_from_the_private_folder(
    service, root
) -> None:
    ticket = reaching(service, make_ticket())
    attachment = await service.upload(
        ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER
    )
    service.repository.get.return_value = attachment
    service.tickets.get.return_value = ticket

    found, path = await service.open_for_download(attachment.id, actor=CUSTOMER)

    assert found is attachment
    assert path == (root / attachment.file_path).resolve()


async def test_the_list_is_of_a_ticket_in_reach(service) -> None:
    ticket = reaching(service, make_ticket())

    await service.list_for_ticket(ticket.id, actor=CUSTOMER)

    service.repository.list_for_ticket.assert_awaited_once_with(ticket.id)


async def test_the_requester_removes_only_their_own_files(service) -> None:
    service.repository.get.return_value = SupportTicketAttachment(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        file_path="x/y.pdf",
        uploaded_by=DESK.id,
    )
    service.tickets.get.return_value = make_ticket()

    with raises_message(ForbiddenException, "support.attachment_remove_not_allowed"):
        await service.delete(uuid.uuid4(), actor=CUSTOMER)


async def test_removing_a_file_keeps_the_row_and_drops_the_bytes(service, root) -> None:
    ticket = reaching(service, make_ticket())
    attachment = await service.upload(
        ticket.id, upload_of("a.pdf", PDF), actor=CUSTOMER
    )
    service.repository.get.return_value = attachment
    service.tickets.get.return_value = ticket
    service.activity.record.reset_mock()

    await service.delete(attachment.id, actor=CUSTOMER)

    service.repository.soft_delete.assert_awaited_once_with(attachment)
    service.tickets.bump_counters.assert_awaited_with(ticket, attachments=-1)
    assert service.activity.record.await_args.args[0] is ActivityAction.DELETE
    assert stored_files(root) == []


# -- The dashboard -----------------------------------------------------------


def test_durations_are_shown_in_hours() -> None:
    assert hours(None) is None
    assert hours(5400) == 1.5
    assert hours(100) == 0.03


async def test_the_dashboard_counts_and_names_everything() -> None:
    service = SupportStatsService(AsyncMock())
    service.repository = AsyncMock()
    service.categories = AsyncMock()
    by_status = dict.fromkeys((status.value for status in TicketStatus), 0)
    by_status.update(open=3, in_progress=2, resolved=1, closed=4, reopened=1)
    service.repository.count_by_status.return_value = by_status
    service.repository.count_by_priority.return_value = {"high": 2}
    billing = uuid.uuid4()
    service.repository.count_by_category.return_value = [(billing, 5), (None, 6)]
    service.repository.average_response_seconds.return_value = 7200.0
    service.repository.average_resolution_seconds.return_value = None
    service.repository.count_escalated.return_value = 1
    service.repository.count_unassigned.return_value = 2
    service.repository.average_satisfaction.return_value = 4.5
    service.categories.get.return_value = MagicMock(slug="qa-billing", name="Billing")
    service.categories.get.return_value.name = "Billing"

    stats = await service.dashboard(assigned_to=DESK.id)

    window = service.repository.count_by_status.await_args.kwargs
    assert window == {"date_from": None, "date_to": None, "assigned_to": DESK.id}
    assert stats.total_tickets == 11
    # Everything not resolved or closed is still being worked.
    assert stats.open_tickets == 6
    assert (stats.in_progress_tickets, stats.reopened_tickets) == (2, 1)
    assert (stats.resolved_tickets, stats.closed_tickets) == (1, 4)
    assert stats.average_response_hours == 2.0
    assert stats.average_resolution_hours is None
    assert [entry.key for entry in stats.by_status] == [s.value for s in TicketStatus]
    assert stats.by_status[0].label == "Open"
    assert {entry.key: entry.count for entry in stats.by_priority} == {
        "low": 0,
        "medium": 0,
        "high": 2,
        "urgent": 0,
    }
    assert [(c.key, c.label, c.count) for c in stats.by_category] == [
        ("qa-billing", "Billing", 5),
        ("uncategorised", "Uncategorised", 6),
    ]


# -- The export --------------------------------------------------------------


def test_every_column_has_a_heading() -> None:
    assert all(isinstance(heading, Message) for heading, _ in COLUMNS)
    assert all(heading.key.startswith("support.export.") for heading, _ in COLUMNS)


@pytest.mark.parametrize("text", ["=HYPERLINK(1)", "+1", "-1", "@SUM(A1)", "\tx"])
def test_a_cell_that_would_be_a_formula_is_made_inert(text: str) -> None:
    assert safe_cell(text) == f"'{text}"


def test_ordinary_text_is_left_as_it_is() -> None:
    assert safe_cell("Charged twice") == "Charged twice"
    assert safe_cell("") == ""


async def test_the_export_is_the_callers_queue_as_csv() -> None:
    service = SupportExportService(AsyncMock())
    service.tickets = AsyncMock()
    service.activity = AsyncMock()
    ticket = make_ticket(
        subject='Charged twice, "again"\nsee invoice',
        is_escalated=True,
        total_replies=2,
        satisfaction_rating=4,
    )
    hostile = make_ticket(ticket_no="TKT-2026-000002", subject="=HYPERLINK(1)")
    for row in (ticket, hostile):
        row.requester, row.assignee, row.category = CUSTOMER, None, None
    service.tickets.list_tickets.return_value = ([ticket, hostile], 2)

    document = await service.export_csv(actor=DESK, status=TicketStatus.OPEN)

    query = service.tickets.list_tickets.await_args.kwargs
    assert query["actor"] is DESK
    assert query["status"] is TicketStatus.OPEN
    # The scope rules still apply: ALL is only what the caller may reach.
    assert query["scope"] is TicketScope.ALL
    heading, row, second = list(csv.reader(io.StringIO(document)))
    assert heading[0] == "Ticket number"
    values = dict(zip(heading, row, strict=True))
    assert values["Subject"] == 'Charged twice, "again"\nsee invoice'
    assert values["Status"] == "Open"
    assert values["Escalated"] == "Yes"
    assert values["Replies"] == "2"
    assert values["Rating"] == "4"
    assert values["Requester email"] == CUSTOMER.email
    assert values["Assigned to"] == ""
    # The customer's own text cannot run as a formula in a spreadsheet.
    assert second[heading.index("Subject")] == "'=HYPERLINK(1)"
    description = service.activity.record.await_args.kwargs["description"]
    assert description.key == "activity.support.exported"
    service.session.commit.assert_awaited_once()
