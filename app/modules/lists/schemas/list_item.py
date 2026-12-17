"""Request and response schemas for list items and their answers."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.categories.schemas.category import CategorySummary
from app.modules.lists.constants import (
    LIST_ITEM_LINK_MAX_LENGTH,
    LIST_ITEM_SLUG_MAX_LENGTH,
    LIST_ITEM_TITLE_MAX_LENGTH,
    LIST_ITEM_VIDEO_LINK_MAX_LENGTH,
    LIST_LINK_PREFIXES,
    MAX_LIST_FIELDS,
    VIDEO_LINK_PREFIXES,
    ListStatus,
    list_field_label_key,
    list_item_label_key,
    status_label,
)
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.shared.custom_fields.constants import CUSTOM_FIELD_KEY_MAX_LENGTH
from app.shared.custom_fields.schemas import stored_value

LIST_DESCRIPTION = (
    "The list the item belongs to: an active category of the List Category "
    "type, from `GET /lists`."
)
LINK_DESCRIPTION = (
    "Where the item leads: `https://...`, `http://...`, a path on the site "
    "(`/about`), an anchor (`#contact`), `mailto:` or `tel:`."
)
VIDEO_DESCRIPTION = "A page on a video site, such as a YouTube or Vimeo link."
IMAGE_DESCRIPTION = (
    "An image from the media library, by id: one you can see there with "
    "`media.view`. To upload a new picture in one step instead, use "
    "`POST /list-items/{item_id}/image`."
)
VALUES_DESCRIPTION = (
    "The answers to the list's fields, each naming its field by `field_id` "
    "or `field_key`. Every active required field must be answered; a field "
    "of another list, an inactive field or the same field twice is refused, "
    "and each answer is checked against its field's type - `GET "
    "/lists/{list_category_id}/form` lists them."
)


def clean_title(value: str) -> str:
    """Collapse runs of whitespace; refuse a title that is only whitespace."""
    title = " ".join(value.split())
    if not title:
        # Translated through `validation.title_blank`.
        raise PydanticCustomError("title_blank", "The title cannot be blank.")
    return title


def clean_link(value: str | None) -> str | None:
    """Trim a link, treat a blank one as none, and refuse unsafe schemes."""
    if value is None:
        return None
    link = value.strip()
    if not link:
        return None
    if not link.lower().startswith(LIST_LINK_PREFIXES):
        # Translated through `validation.link_not_allowed`.
        raise PydanticCustomError(
            "link_not_allowed",
            "A link must start with http://, https://, /, #, mailto: or tel:.",
        )
    return link


def clean_video_link(value: str | None) -> str | None:
    """Trim a video link, treat a blank one as none; web addresses only."""
    if value is None:
        return None
    link = value.strip()
    if not link:
        return None
    if not link.lower().startswith(VIDEO_LINK_PREFIXES):
        # Translated through `validation.video_link_not_allowed`.
        raise PydanticCustomError(
            "video_link_not_allowed",
            "A video link must start with http:// or https://.",
        )
    return link


class ListItemValueInput(BaseModel):
    """One answer, on the way in.

    The value is checked against its field's type by the service - `"abc"`
    for a number field is a 400, not a stored string that breaks the next
    reader. JSON numbers and booleans are accepted and taken as text.
    """

    field_id: uuid.UUID | None = Field(
        default=None, description="The field answered. Wins over `field_key`."
    )
    field_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=CUSTOM_FIELD_KEY_MAX_LENGTH,
        description="The field answered, by its key, when `field_id` is left out.",
    )
    value: str | list[str] | None = Field(
        default=None,
        description="Text, or a list of ticked options for a checkbox field. "
        "For an image field, the URL of a library file.",
    )

    @field_validator("value", mode="before")
    @classmethod
    def _as_text(cls, value: Any) -> Any:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int | float):
            return str(value)
        return value

    @model_validator(mode="after")
    def _names_a_field(self) -> "ListItemValueInput":
        if self.field_id is None and not self.field_key:
            # Translated through `validation.field_unnamed`.
            raise PydanticCustomError(
                "field_unnamed", "Name the field by field_id or field_key."
            )
        return self


class _ListItemFields(BaseModel):
    """Validators shared by the create and update payloads."""

    @field_validator("link", check_fields=False)
    @classmethod
    def _check_link(cls, value: str | None) -> str | None:
        return clean_link(value)

    @field_validator("video_link", check_fields=False)
    @classmethod
    def _check_video_link(cls, value: str | None) -> str | None:
        return clean_video_link(value)


class ListItemCreate(_ListItemFields):
    """A new item, answering its list's fields.

    Goes last in its list unless `sort_order` says otherwise. `slug` is
    optional: left out, it is derived from the title. `title` and
    `description` are stored as the request language's wording.
    """

    title: str = Field(
        min_length=1,
        max_length=LIST_ITEM_TITLE_MAX_LENGTH,
        examples=["How do I reset my password?"],
    )
    description: str | None = None
    link: str | None = Field(
        default=None, max_length=LIST_ITEM_LINK_MAX_LENGTH, description=LINK_DESCRIPTION
    )
    video_link: str | None = Field(
        default=None,
        max_length=LIST_ITEM_VIDEO_LINK_MAX_LENGTH,
        description=VIDEO_DESCRIPTION,
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    list_category_id: uuid.UUID = Field(description=LIST_DESCRIPTION)
    sort_order: int | None = Field(
        default=None,
        ge=0,
        description="Position in the list; after the last item when left out.",
    )
    status: ListStatus = ListStatus.ACTIVE
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=LIST_ITEM_SLUG_MAX_LENGTH,
        description="Optional; generated from the title when left out.",
    )
    values: list[ListItemValueInput] = Field(
        default_factory=list, max_length=MAX_LIST_FIELDS, description=VALUES_DESCRIPTION
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        return clean_title(value)


class ListItemUpdate(_ListItemFields):
    """Partial update; omitted fields are left alone.

    `values` replaces the whole set of answers, which is what a form
    submission means; answers to fields that are inactive now are kept.
    Moving the item to another list needs `values` for that list in the same
    request whenever it holds answers. `image_media_id: null` removes its
    picture. `title` and `description` change the wording in the request
    language only.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=LIST_ITEM_TITLE_MAX_LENGTH
    )
    description: str | None = None
    link: str | None = Field(
        default=None, max_length=LIST_ITEM_LINK_MAX_LENGTH, description=LINK_DESCRIPTION
    )
    video_link: str | None = Field(
        default=None, max_length=LIST_ITEM_VIDEO_LINK_MAX_LENGTH
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    list_category_id: uuid.UUID | None = Field(
        default=None,
        description="Move the item to another list, where it goes last.",
    )
    sort_order: int | None = Field(default=None, ge=0)
    status: ListStatus | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=LIST_ITEM_SLUG_MAX_LENGTH,
        description="A new address. Anything linking to the old one stops "
        "finding it.",
    )
    values: list[ListItemValueInput] | None = Field(
        default=None, max_length=MAX_LIST_FIELDS, description=VALUES_DESCRIPTION
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None


class ListItemReorder(BaseModel):
    """Every item of the list, in the order they should appear."""

    ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Every live item's id of the same list, this one included, "
        "in the desired order.",
    )

    @field_validator("ids")
    @classmethod
    def _no_duplicates(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(ids)) != len(ids):
            # Translated through `validation.ids_repeated`.
            raise PydanticCustomError("ids_repeated", "An id is listed twice.")
        return ids


class ListItemImageChoice(BaseModel):
    """An image already in the media library, to be an item's picture."""

    media_id: uuid.UUID = Field(
        description="A live library image within the reach of your "
        "`media.view` grant: from `GET /media/picker?accept=image`."
    )


# -- Responses ------------------------------------------------------------


class ListItemValueRead(BaseModel):
    """One answer, carrying enough of its field to render itself."""

    field_id: uuid.UUID
    field_key: str
    field_name: str = Field(description="The field's name, in the request language.")
    field_type: str
    field_requiredness: bool
    field_status: str = Field(
        description="An answer to an inactive field is kept, but no longer asked."
    )
    value: str | list[str] | None = Field(
        description="Text, or the ticked options of a checkbox field."
    )

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if isinstance(data, dict) or not hasattr(data, "field"):
            return data
        field = data.field
        return {
            "field_id": field.id,
            "field_key": field.field_key,
            "field_name": lookup_or(list_field_label_key(field.id), field.field_name)
            or field.field_name,
            "field_type": field.field_type,
            "field_requiredness": field.field_requiredness,
            "field_status": field.status,
            "value": stored_value(data),
        }


def _form_order(rows: Any) -> Any:
    """Answers in the order the list's form asks its fields."""
    if not isinstance(rows, list) or not all(hasattr(row, "field") for row in rows):
        return rows
    return sorted(rows, key=lambda row: (row.field.sort_order, row.field.field_key))


class _LocalizedItem(BaseModel):
    """Swaps the stored title and description for the reader's language.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedItem":
        self.title = lookup_or(list_item_label_key(self.slug), self.title) or (
            self.title
        )
        fields = type(self).model_fields
        if "description" in fields:
            self.description = lookup_or(  # type: ignore[attr-defined]
                list_item_label_key(self.slug, "description"),
                self.description,  # type: ignore[attr-defined]
            )
        if "status_label" in fields:
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class ListItemRead(_LocalizedItem):
    """An item as the admin panel edits it, with every stored answer."""

    description: str | None
    link: str | None
    video_link: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The picture's library file: title, alternative text, size."
    )
    list_category_id: uuid.UUID
    list_category: CategorySummary = Field(description="The list it is in.")
    sort_order: int
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    values: list[ListItemValueRead] = Field(
        default_factory=list, description="In the order the form asks its fields."
    )
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    @field_validator("values", mode="before")
    @classmethod
    def _in_form_order(cls, rows: Any) -> Any:
        return _form_order(rows)


class ListItemSummary(_LocalizedItem):
    """Compact form, for a reorder's answer."""

    link: str | None
    image: str | None
    list_category_id: uuid.UUID
    sort_order: int
    status: str
    status_label: str = ""


class ListItemPublic(_LocalizedItem):
    """An item as the website shows it.

    No status (the website only sees active items) and no audit trail.
    `values` holds the answers to the list's active fields as
    `{field_key: value}`, typed: a number, a boolean, a list for a checkbox,
    otherwise text; null where the item gave no answer.
    """

    description: str | None
    link: str | None
    video_link: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    image_media: MediaPublicRead | None = Field(
        description="The picture with its alternative text and size."
    )
    sort_order: int
    values: dict[str, Any] = Field(default_factory=dict)

    @field_validator("values", mode="before")
    @classmethod
    def _filled_by_the_service(cls, value: Any) -> Any:
        # Built from a row, `values` is its answer rows; the service keys
        # them by field, for the list's active fields only.
        return value if isinstance(value, dict) else {}
