"""What the media picker popup is told: which files to list and what it may offer.

The popup lists files with `GET /media/picker` and learns from
`GET /media/picker/options` whether to offer an upload and what a file must
be. Both are worked out here without a database.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.media.constants import MAX_BATCH_UPLOAD, MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import kinds_in_order, picker_options
from app.modules.permissions.constants import DataScope
from app.shared.repositories.filters import FilterOperator


def caller(**scopes: DataScope) -> SimpleNamespace:
    """A signed-in user holding `media.<action>` at each given scope."""
    return SimpleNamespace(
        id=uuid.uuid4(),
        permission_scopes={
            f"media.{action}": scope for action, scope in scopes.items()
        },
    )


# -- The kinds a field takes --------------------------------------------------


@pytest.mark.parametrize(
    ("accept", "kinds"),
    [
        (None, [MediaType.IMAGE, MediaType.DOCUMENT, MediaType.VIDEO]),
        ([], [MediaType.IMAGE, MediaType.DOCUMENT, MediaType.VIDEO]),
        ([MediaType.VIDEO, MediaType.IMAGE], [MediaType.IMAGE, MediaType.VIDEO]),
        ([MediaType.DOCUMENT, MediaType.DOCUMENT], [MediaType.DOCUMENT]),
    ],
)
def test_the_kinds_asked_for_come_once_each_images_first(accept, kinds) -> None:
    assert kinds_in_order(accept) == kinds


# -- Options --------------------------------------------------------------------


def test_an_uploader_is_offered_the_upload() -> None:
    options = picker_options(caller(view=DataScope.ALL, create=DataScope.ALL))

    assert options.can_upload is True
    assert options.reach is DataScope.ALL
    assert options.reach_label == "All"
    assert options.max_batch_upload == MAX_BATCH_UPLOAD


def test_a_viewer_only_chooses_among_their_own_uploads() -> None:
    options = picker_options(caller(view=DataScope.OWN))

    assert options.can_upload is False
    assert options.reach is DataScope.OWN


def test_an_image_field_gets_the_image_rules_only(monkeypatch) -> None:
    monkeypatch.setattr(settings, "max_image_size_mb", 7)

    options = picker_options(caller(view=DataScope.ALL), [MediaType.IMAGE])

    (rules,) = options.kinds
    assert rules.media_type is MediaType.IMAGE
    assert rules.label == "Image"
    assert rules.extensions == [".gif", ".jpeg", ".jpg", ".png", ".webp"]
    # `.jpg` and `.jpeg` are one type, listed once.
    assert rules.mime_types == ["image/gif", "image/jpeg", "image/png", "image/webp"]
    assert rules.max_size_mb == 7
    assert options.input_accept == (
        ".gif,.jpeg,.jpg,.png,.webp,image/gif,image/jpeg,image/png,image/webp"
    )


def test_a_field_taking_everything_gets_every_kinds_rules() -> None:
    options = picker_options(caller(view=DataScope.ALL))

    assert [rules.media_type for rules in options.kinds] == list(MediaType)
    assert ".pdf" in options.input_accept
    assert "video/mp4" in options.input_accept
    assert ".svg" not in options.input_accept


def test_the_options_read_in_the_request_language() -> None:
    token = set_current_language(Language.BN)
    try:
        options = picker_options(caller(view=DataScope.OWN), [MediaType.VIDEO])
    finally:
        reset_language(token)

    assert options.reach_label == "নিজের"
    assert options.kinds[0].label == "ভিডিও"


# -- Listing -------------------------------------------------------------------


async def test_the_picker_lists_only_the_kinds_asked_for() -> None:
    service = MediaService(AsyncMock())
    service.repository = AsyncMock()
    service.repository.paginate.return_value = ([], 0)

    await service.list_pickable(
        object(), accept=[MediaType.IMAGE, MediaType.VIDEO], search="logo"
    )

    kwargs = service.repository.paginate.await_args.kwargs
    (only_kinds,) = kwargs["filters"]
    assert (only_kinds.field, only_kinds.operator, only_kinds.value) == (
        "media_type",
        FilterOperator.IN,
        ["image", "video"],
    )
    assert kwargs["search"] == "logo"
    # Live files only: the trash is never offered.
    assert "include_deleted" not in kwargs
