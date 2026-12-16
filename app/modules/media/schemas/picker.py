"""What the media picker offers a caller, besides the files themselves.

The admin panel opens the picker wherever a record takes a library file: a
category's image, a gallery's files. It shows the files to choose from
(`GET /media/picker`) and, when the caller may upload, a way to add one
(`POST /media`). These options tell it which of the two to show and what a
file must be, so the browser can refuse a wrong file before sending it.
"""

from pydantic import BaseModel, Field

from app.modules.media.constants import MediaType
from app.modules.permissions.constants import DataScope


class MediaKindRules(BaseModel):
    """What one kind of file must be to go into the library."""

    media_type: MediaType
    label: str = Field(description="The kind, in the request language.")
    extensions: list[str] = Field(
        description="Accepted extensions, lower case with the dot, sorted.",
        examples=[[".gif", ".jpeg", ".jpg", ".png", ".webp"]],
    )
    mime_types: list[str] = Field(description="The types those extensions are.")
    max_size_mb: int = Field(description="The largest file of this kind.")


class MediaPickerOptions(BaseModel):
    """What the picker may offer the signed-in user, for the kinds asked for."""

    can_upload: bool = Field(
        description="Whether to offer uploading a new file: the caller holds "
        "`media.create`."
    )
    reach: DataScope = Field(
        description="Whose files the picker lists: `own` for only the "
        "caller's uploads, `all` for the whole library."
    )
    reach_label: str = Field(description="`reach`, in the request language.")
    kinds: list[MediaKindRules] = Field(
        description="The rules of each kind asked for, images first."
    )
    input_accept: str = Field(
        description="The value for a file input's `accept` attribute: every "
        "extension and type of those kinds.",
        examples=[".gif,.jpeg,.jpg,.png,.webp,image/gif,image/jpeg,image/png"],
    )
    max_batch_upload: int = Field(description="Files one `POST /media/batch` takes.")
