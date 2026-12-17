"""Constants for the media module.

The media library holds every file the platform serves: images, documents
and videos. Other records point at a file of the library - a category's
image, a gallery's items - rather than at an upload of their own, so a file
is uploaded once and used anywhere.

A file's title, alternative text and caption are shown in the reader's
language: the `translations` table holds them per language under
`labels.media_file.<id>.*`, and the row's own columns are the last fallback.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

#: Where `app/main.py` mounts the local upload directory for HTTP access.
#: `LocalStorageBackend` builds its URLs from the same constant, so the two
#: cannot drift apart.
MEDIA_MOUNT_PATH = "/media"

#: Key prefix of the library's files, followed by the year and month of the
#: upload: `library/2026/12/<uuid>.png`.
LIBRARY_SUBDIRECTORY = "library"

#: Bytes read from the start of an upload to recognise its type and, for an
#: image, its size in pixels. A JPEG's size can sit behind its EXIF and
#: colour-profile blocks, which together rarely pass a few hundred kilobytes.
HEAD_BYTES = 1024 * 1024

#: Files one batch upload may carry.
MAX_BATCH_UPLOAD = 20

MEDIA_TITLE_MAX_LENGTH = 255
MEDIA_ALT_TEXT_MAX_LENGTH = 500
MEDIA_FILE_NAME_MAX_LENGTH = 255
MEDIA_KEY_MAX_LENGTH = 500
MEDIA_URL_MAX_LENGTH = 500
MEDIA_MIME_TYPE_MAX_LENGTH = 100
MEDIA_TYPE_MAX_LENGTH = 20
MEDIA_EXTENSION_MAX_LENGTH = 10

#: Columns a free-text search looks at.
MEDIA_SEARCH_FIELDS = ("title", "file_name")


class MediaType(StrEnum):
    """What kind of file a library item is, decided by its extension.

    Display names live under `labels.media_type.<value>`.
    """

    IMAGE = "image"
    DOCUMENT = "document"
    VIDEO = "video"


class MediaUsageKind(StrEnum):
    """How a record uses a library file.

    Display names live under `labels.media_usage.<value>`.
    """

    CATEGORY_IMAGE = "category_image"
    CATEGORY_FIELD = "category_field"
    GALLERY_ITEM = "gallery_item"
    GALLERY_COVER = "gallery_cover"
    MENU_IMAGE = "menu_image"
    LIST_ITEM_IMAGE = "list_item_image"
    #: An `image` field of a list, answered with the file's URL.
    LIST_ITEM_FIELD = "list_item_field"
    POST_IMAGE = "post_image"
    POST_VIDEO = "post_video"
    #: A post's social preview image.
    POST_OG_IMAGE = "post_og_image"
    #: An `image` custom field of a post, holding the file's URL.
    POST_FIELD = "post_field"
    #: An `image` site setting, such as the logo.
    SETTING_IMAGE = "setting_image"
    #: A notification's picture.
    NOTIFICATION_IMAGE = "notification_image"
    #: The image an announcement shows.
    ANNOUNCEMENT_IMAGE = "announcement_image"


def media_type_label(media_type: str) -> "Message":
    """The kind of file as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.media_type.{media_type}")


def media_usage_label(kind: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.media_usage.{kind}")


# -- Label keys -----------------------------------------------------------


def media_label_prefix(media_id: uuid.UUID) -> str:
    """Prefix shared by every label of one file, ending in a dot."""
    return f"labels.media_file.{media_id.hex}."


def media_label_key(media_id: uuid.UUID, field: str = "title") -> str:
    """`labels.media_file.<hex id>.title`, `.alt_text` or `.caption`."""
    return f"{media_label_prefix(media_id)}{field}"


#: Fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("title", "alt_text", "caption")
