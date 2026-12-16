"""The media library's rules, with the database faked.

Choosing files for another record (`MediaPicker`), and what `MediaService`
refuses or cleans up: a file in use, a purge outside the trash, a batch with
one bad file, an upload whose row could not be saved.
"""

import io
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import UploadFile

from app.core.constants import Language
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    ValidationException,
)
from app.core.i18n import reset_language, set_current_language
from app.modules.media.constants import MediaType, MediaUsageKind, media_label_prefix
from app.modules.media.models.media_file import MediaFile
from app.modules.media.schemas.media_file import MediaFileUpdate
from app.modules.media.services import media as media_module
from app.modules.media.services.media import MediaService, default_title
from app.modules.media.services.picker import MediaPicker
from app.modules.media.usage import MediaUse
from app.modules.permissions.constants import DataScope
from tests.unit.factories import make_media
from tests.unit.helpers import raises_message
from tests.unit.media_samples import png


def actor_with(scope: DataScope | None) -> SimpleNamespace:
    scopes = {} if scope is None else {"media.view": scope}
    return SimpleNamespace(id=uuid.uuid4(), permission_scopes=scopes)


def session_finding(*rows: MediaFile) -> AsyncMock:
    session = AsyncMock()
    session.execute.return_value = MagicMock(scalars=MagicMock(return_value=list(rows)))
    return session


def where_clause(session: AsyncMock) -> str:
    statement = session.execute.await_args.args[0]
    return str(statement.whereclause)


# -- Choosing files ---------------------------------------------------------


async def test_choosing_files_takes_media_view() -> None:
    session = session_finding()

    with raises_message(ForbiddenException, "auth.permission_required"):
        await MediaPicker(session).pick([uuid.uuid4()], actor=actor_with(None))

    session.execute.assert_not_awaited()


async def test_choosing_nothing_asks_nothing() -> None:
    session = session_finding()

    assert await MediaPicker(session).pick([], actor=actor_with(None)) == []

    session.execute.assert_not_awaited()


async def test_an_own_grant_reaches_only_the_callers_uploads() -> None:
    media = make_media()
    session = session_finding(media)

    await MediaPicker(session).pick([media.id], actor=actor_with(DataScope.OWN))

    assert "media_files.created_by" in where_clause(session)
    assert "media_files.deleted_at IS NULL" in where_clause(session)


async def test_an_all_grant_reaches_every_live_file() -> None:
    media = make_media()
    session = session_finding(media)

    await MediaPicker(session).pick([media.id], actor=actor_with(DataScope.ALL))

    assert "created_by" not in where_clause(session)


async def test_files_come_back_in_the_order_chosen() -> None:
    first, second = make_media(), make_media()
    session = session_finding(first, second)

    chosen = await MediaPicker(session).pick([second.id, first.id], actor=None)

    assert chosen == [second, first]


async def test_a_file_out_of_reach_reads_as_unknown() -> None:
    session = session_finding(make_media())

    with raises_message(BadRequestException, "media.unknown"):
        await MediaPicker(session).pick([uuid.uuid4()], actor=None)


async def test_a_file_of_the_wrong_kind_is_refused() -> None:
    document = make_media(media_type=MediaType.DOCUMENT.value)
    session = session_finding(document)

    with raises_message(BadRequestException, "media.wrong_type"):
        await MediaPicker(session).pick_one(
            document.id, actor=None, accept={MediaType.IMAGE}
        )


# -- Titles -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("file_name", "title"),
    [
        ("summer-trip_01.jpg", "summer trip 01"),
        ("annual  report.2026.pdf", "annual report.2026"),
        (".env", ".env"),
        ("___.png", "___.png"),
        ("a" * 400 + ".png", "a" * 255),
    ],
)
def test_a_title_is_made_from_the_file_name(file_name: str, title: str) -> None:
    assert default_title(file_name) == title


# -- The service ------------------------------------------------------------


@pytest.fixture
def storage() -> MagicMock:
    backend = MagicMock()
    backend.save = AsyncMock(side_effect=lambda source, *, key, **_: f"/media/{key}")
    backend.delete = AsyncMock()
    return backend


@pytest.fixture
def service(storage) -> MediaService:
    service = MediaService(AsyncMock(), storage)
    service.repository = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), remove_prefix=AsyncMock())
    return service


@pytest.fixture
def no_uses(monkeypatch) -> None:
    monkeypatch.setattr(media_module, "find_uses", AsyncMock(return_value=[]))


def a_use() -> MediaUse:
    return MediaUse(
        kind=MediaUsageKind.GALLERY_ITEM,
        record_id=uuid.uuid4(),
        name="Summer",
        slug="summer",
    )


async def test_a_file_in_use_stays_out_of_the_trash(service, monkeypatch) -> None:
    service.repository.get_or_raise.return_value = make_media()
    monkeypatch.setattr(media_module, "find_uses", AsyncMock(return_value=[a_use()]))

    with raises_message(ConflictException, "media.in_use"):
        await service.delete(uuid.uuid4())

    service.repository.soft_delete.assert_not_awaited()


async def test_only_a_file_in_the_trash_is_deleted_for_good(service, no_uses) -> None:
    service.repository.get_or_raise.return_value = make_media(deleted_at=None)

    with raises_message(ConflictException, "media.not_in_trash"):
        await service.purge(uuid.uuid4())

    service.repository.delete.assert_not_awaited()


async def test_a_purge_removes_the_row_labels_and_bytes(
    service, storage, no_uses
) -> None:
    media = make_media(deleted_at="yesterday")
    service.repository.get_or_raise.return_value = media

    await service.purge(media.id)

    service.labels.remove_prefix.assert_awaited_once_with(media_label_prefix(media.id))
    service.repository.delete.assert_awaited_once_with(media)
    service.session.commit.assert_awaited_once()
    storage.delete.assert_awaited_once_with(media.storage_key)


async def test_a_purge_survives_bytes_that_cannot_be_removed(
    service, storage, no_uses
) -> None:
    service.repository.get_or_raise.return_value = make_media(deleted_at="yesterday")
    storage.delete.side_effect = OSError("busy")

    await service.purge(uuid.uuid4())

    service.session.commit.assert_awaited_once()


async def test_a_file_in_use_is_not_purged_either(service, monkeypatch) -> None:
    service.repository.get_or_raise.return_value = make_media(deleted_at="yesterday")
    monkeypatch.setattr(media_module, "find_uses", AsyncMock(return_value=[a_use()]))

    with raises_message(ConflictException, "media.in_use"):
        await service.purge(uuid.uuid4())


async def test_restoring_a_live_file_writes_nothing(service) -> None:
    media = make_media(deleted_at=None)
    service.repository.get_or_raise.return_value = media

    assert await service.restore(media.id) is media

    service.repository.restore.assert_not_awaited()


async def test_another_languages_wording_goes_to_the_labels_only(service) -> None:
    media = make_media()
    service.repository.get_or_raise.return_value = media
    service.repository.update.side_effect = lambda row, **values: row

    token = set_current_language(Language.BN)
    try:
        await service.update(media.id, MediaFileUpdate(title="লোগো"))
    finally:
        reset_language(token)

    assert service.repository.update.await_args.kwargs == {"updated_by": None}
    language, labels = service.labels.write.await_args.args
    assert language is Language.BN
    assert labels == {f"{media_label_prefix(media.id)}title": "লোগো"}


async def test_a_null_title_is_ignored(service) -> None:
    media = make_media()
    service.repository.get_or_raise.return_value = media

    assert await service.update(media.id, MediaFileUpdate(title=None)) is media

    service.repository.update.assert_not_awaited()


# -- Uploading --------------------------------------------------------------


def upload_of(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


async def test_a_batch_with_one_bad_file_stores_none(service, storage) -> None:
    files = [upload_of("a.png", png(2, 2)), upload_of("b.png", b"not a picture")]

    with raises_message(ValidationException, "media.batch_file_refused"):
        await service.upload_many(files)

    storage.save.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_an_upload_whose_row_fails_removes_its_file(service, storage) -> None:
    service.repository.create.side_effect = RuntimeError("database down")

    with pytest.raises(RuntimeError):
        await service.upload(upload_of("logo.png", png(2, 2)))

    (saved_key,) = [call.kwargs["key"] for call in storage.save.await_args_list]
    storage.delete.assert_awaited_once_with(saved_key)
    service.session.commit.assert_not_awaited()


async def test_an_upload_is_titled_after_its_file(service) -> None:
    service.repository.create.side_effect = lambda **values: make_media(**values)

    media = await service.upload(upload_of("team-photo.png", png(30, 20)))

    assert media.title == "team photo"
    assert (media.width, media.height) == (30, 20)
    assert media.storage_key.startswith("library/")
    service.session.commit.assert_awaited_once()


async def test_a_service_without_storage_cannot_upload() -> None:
    with pytest.raises(RuntimeError, match="storage backend"):
        await MediaService(AsyncMock()).add_upload(upload_of("a.png", png(1, 1)))
