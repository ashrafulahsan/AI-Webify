"""Constants and vocabulary for announcements.

Ported from bwin's announcements. An **announcement** is a popup, header bar
or footer bar on the website, shown to visitors who are not signed in
(`for_guests`) and to the holders of the roles in `announcement_roles`.

Its title, content and button text are translated: they live in the
`translations` table under `labels.announcement.<id hex>.*`, keyed by id
because an announcement has no slug, and the row's columns hold the default
language.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

ANNOUNCEMENT_TITLE_MAX_LENGTH = 200
ANNOUNCEMENT_CONTENT_MAX_LENGTH = 5_000
ANNOUNCEMENT_LINK_MAX_LENGTH = 500
ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH = 100
ANNOUNCEMENT_ENUM_MAX_LENGTH = 20
#: More roles than a platform will ever define; only stops a runaway payload.
MAX_ANNOUNCEMENT_ROLES = 100

#: Where search looks: the default language's wording.
ANNOUNCEMENT_SEARCH_FIELDS = ["title", "content", "button_text"]


class AnnouncementPlacement(StrEnum):
    """Where on the website an announcement is shown.

    Display names live under `labels.announcement_placement.<value>`.
    """

    POPUP = "popup"
    HEADER = "header"
    FOOTER = "footer"


class AnnouncementContentType(StrEnum):
    """What an announcement shows.

    Display names live under `labels.announcement_content_type.<value>`.
    """

    #: `content` is shown.
    TEXT = "text"
    #: The library image `image_media_id` is shown.
    IMAGE = "image"


#: The fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("title", "content", "button_text")


# -- Label keys -----------------------------------------------------------


def announcement_label_prefix(announcement_id: uuid.UUID) -> str:
    """Prefix shared by every label of one announcement, ending in a dot."""
    return f"labels.announcement.{announcement_id.hex}."


def announcement_label_key(announcement_id: uuid.UUID, field: str = "title") -> str:
    """`labels.announcement.<hex id>.<field>`, for a field in `LABEL_FIELDS`."""
    return f"{announcement_label_prefix(announcement_id)}{field}"


def placement_label(value: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.announcement_placement.{value}")


def content_type_label(value: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.announcement_content_type.{value}")
