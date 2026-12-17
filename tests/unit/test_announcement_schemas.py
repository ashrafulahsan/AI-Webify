"""What an announcement payload accepts, and how one reads in each language.

Titles are trimmed and never blank, blank text is none, links are paths or
web, mail and phone addresses (never a script), repeated roles count once.
Responses swap in the reader's language, name the placement and content
type, and show an emptied field as empty in every language.
"""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.announcements.constants import announcement_label_key
from app.modules.announcements.models.announcement import (
    Announcement,
    AnnouncementRole,
)
from app.modules.announcements.schemas.announcement import (
    ActiveAnnouncements,
    AnnouncementCreate,
    AnnouncementPublicRead,
    AnnouncementRead,
    AnnouncementUpdate,
)
from tests.unit.factories import make_media, make_role

CUSTOMER = make_role("customer", level=10)


def create(**fields) -> AnnouncementCreate:
    return AnnouncementCreate.model_validate(
        {"title": "Spring offer", "placement": "header", **fields}
    )


def error_types(caught: pytest.ExceptionInfo[ValidationError]) -> set[str]:
    return {error["type"] for error in caught.value.errors()}


def make_announcement(**values) -> Announcement:
    defaults = {
        "id": uuid.uuid4(),
        "title": "Spring offer",
        "placement": "popup",
        "content_type": "text",
        "content": "Twenty percent off.",
        "image_media_id": None,
        "image_link": None,
        "button_text": None,
        "button_link": None,
        "is_dismissible": True,
        "for_guests": True,
        "is_active": True,
        "activated_at": None,
        "created_by": None,
        "updated_by": None,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 12, 2, tzinfo=UTC),
        "deleted_at": None,
    }
    announcement = Announcement(**{**defaults, **values})
    announcement.audience_roles = [AnnouncementRole(role_id=CUSTOMER.id, role=CUSTOMER)]
    announcement.image_media = None
    return announcement


@pytest.fixture
def in_bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


# -- Requests ---------------------------------------------------------------


def test_a_new_announcement_starts_switched_off_as_text() -> None:
    payload = create()

    assert payload.is_active is False
    assert payload.content_type == "text"
    assert payload.is_dismissible is True
    assert payload.for_guests is False
    assert payload.role_ids == []


def test_the_title_is_trimmed() -> None:
    assert create(title="  Spring   offer ").title == "Spring offer"


def test_a_blank_title_is_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        create(title="   ")

    assert error_types(caught) == {"title_blank"}


def test_an_unknown_placement_is_refused() -> None:
    with pytest.raises(ValidationError):
        create(placement="sidebar")


def test_blank_text_is_none() -> None:
    payload = create(content="  ", button_text="")

    assert payload.content is None
    assert payload.button_text is None


@pytest.mark.parametrize(
    "link", ["/offers", "https://example.com/offers", "mailto:hello@example.com"]
)
def test_a_link_may_be_a_path_or_an_address(link: str) -> None:
    assert create(button_link=link).button_link == link
    assert create(image_link=f" {link} ").image_link == link


@pytest.mark.parametrize(
    "link", ["javascript:alert(1)", "data:text/html,hi", "ftp://x"]
)
def test_a_script_or_other_scheme_is_refused_as_a_link(link: str) -> None:
    with pytest.raises(ValidationError) as caught:
        create(button_link=link)

    assert error_types(caught) == {"link_not_allowed"}


def test_a_blank_link_is_none() -> None:
    assert create(button_link="  ").button_link is None


def test_a_role_named_twice_counts_once() -> None:
    role = str(uuid.uuid4())

    assert create(role_ids=[role, role]).role_ids == [uuid.UUID(role)]


def test_an_update_sends_only_what_changes() -> None:
    payload = AnnouncementUpdate.model_validate({"title": " New ", "content": None})

    assert payload.model_dump(exclude_unset=True) == {
        "title": "New",
        "content": None,
    }


def test_an_update_refuses_a_blank_title() -> None:
    with pytest.raises(ValidationError) as caught:
        AnnouncementUpdate.model_validate({"title": "  "})

    assert error_types(caught) == {"title_blank"}


# -- Responses --------------------------------------------------------------


def test_the_admin_read_names_its_enums_and_audience() -> None:
    read = AnnouncementRead.model_validate(make_announcement())

    assert read.placement_label == "Popup"
    assert read.content_type_label == "Text"
    assert [role.id for role in read.roles] == [CUSTOMER.id]
    assert read.image_media is None


def test_the_read_is_in_the_readers_language(translations, in_bengali) -> None:
    announcement = make_announcement(button_text="Shop", button_link="/shop")
    translations(announcement_label_key(announcement.id), Language.BN, "বসন্তের অফার")
    translations(
        announcement_label_key(announcement.id, "button_text"), Language.BN, "কিনুন"
    )

    read = AnnouncementRead.model_validate(announcement)

    assert read.title == "বসন্তের অফার"
    assert read.button_text == "কিনুন"
    # No Bengali content yet: the default language's stands in.
    assert read.content == "Twenty percent off."
    assert read.placement_label == "পপআপ"
    assert read.content_type_label == "লেখা"


def test_an_emptied_field_reads_empty_in_every_language(
    translations, in_bengali
) -> None:
    announcement = make_announcement(content=None)
    translations(
        announcement_label_key(announcement.id, "content"), Language.BN, "পুরোনো লেখা"
    )

    assert AnnouncementRead.model_validate(announcement).content is None


def test_the_website_read_carries_the_image_and_no_audience() -> None:
    image = make_media(alt_text="A sale banner")
    announcement = make_announcement(content_type="image", image_media_id=image.id)
    announcement.image_media = image

    read = AnnouncementPublicRead.model_validate(announcement)
    shown = read.model_dump()

    assert shown["image"]["url"] == image.url
    assert shown["image"]["alt_text"] == "A sale banner"
    assert "roles" not in shown
    assert "is_active" not in shown
    assert "for_guests" not in shown
    assert shown["updated_at"] == datetime(2026, 12, 2, tzinfo=UTC)


def test_a_placement_with_nothing_to_show_is_null() -> None:
    assert ActiveAnnouncements().model_dump() == {
        "popup": None,
        "header": None,
        "footer": None,
    }
