"""A media file's title as the reader sees it.

The `translations` table holds each title, alternative text and caption per
language; the row's own columns are the fallback. Exceptions render at once
and use `media_title`. Activity entries are stored and rendered again for
each reader, so they keep the key, through `media_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.media.constants import media_label_key

if TYPE_CHECKING:
    from app.modules.media.models.media_file import MediaFile


def media_title(media: "MediaFile") -> str:
    """The file's title in the request language."""
    return lookup_or(media_label_key(media.id), media.title) or media.title


def media_label(media: "MediaFile") -> Message:
    """The file's title for a message that is stored and read again later."""
    return Message.label(media_label_key(media.id), media.title)
