"""Request and response schemas for menu items."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.categories.schemas.category import CategorySummary
from app.modules.media.schemas.media_file import MediaBrief
from app.modules.menus.constants import (
    MENU_ICON_MAX_LENGTH,
    MENU_LINK_MAX_LENGTH,
    MENU_LINK_PREFIXES,
    MENU_TITLE_MAX_LENGTH,
    MenuStatus,
    menu_label_key,
    status_label,
)

LINK_DESCRIPTION = (
    "Where the item leads: `https://...`, `http://...`, a path on the site "
    "(`/about`), an anchor (`#contact`), `mailto:` or `tel:`. Leave it out "
    "for a heading that only opens a submenu."
)
IMAGE_DESCRIPTION = (
    "An image from the media library, by id: one you can see there with "
    "`media.view`. To upload a new picture in one step instead, use "
    "`POST /menus/{menu_id}/image`."
)
CATEGORY_DESCRIPTION = (
    "The navigation the item belongs to: an active category of the Menu "
    "Category type, from `GET /menus/categories`."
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
    if not link.lower().startswith(MENU_LINK_PREFIXES):
        # Translated through `validation.link_not_allowed`.
        raise PydanticCustomError(
            "link_not_allowed",
            "A link must start with http://, https://, /, #, mailto: or tel:.",
        )
    return link


def clean_icon(value: str | None) -> str | None:
    """Trim an icon name, treating a blank one as none."""
    if value is None:
        return None
    return value.strip() or None


class _MenuFields(BaseModel):
    """Validators shared by the create and update payloads."""

    @field_validator("link", check_fields=False)
    @classmethod
    def _check_link(cls, value: str | None) -> str | None:
        return clean_link(value)

    @field_validator("icon", check_fields=False)
    @classmethod
    def _check_icon(cls, value: str | None) -> str | None:
        return clean_icon(value)


class MenuCreate(_MenuFields):
    """A new menu item.

    `parent_id` is optional; leave it out for a top-level item. A parent must
    belong to the same navigation. `title` and `description` are stored as
    the request language's wording.
    """

    title: str = Field(
        min_length=1, max_length=MENU_TITLE_MAX_LENGTH, examples=["About us"]
    )
    description: str | None = None
    icon: str | None = Field(
        default=None,
        max_length=MENU_ICON_MAX_LENGTH,
        description="An icon name the website's theme understands.",
    )
    link: str | None = Field(
        default=None,
        max_length=MENU_LINK_MAX_LENGTH,
        description=LINK_DESCRIPTION,
        examples=["/about"],
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    menu_category_id: uuid.UUID = Field(description=CATEGORY_DESCRIPTION)
    parent_id: uuid.UUID | None = None
    sort_order: int | None = Field(
        default=None,
        ge=0,
        description="Position among its siblings; after the last one when left out.",
    )
    status: MenuStatus = MenuStatus.ACTIVE

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        return clean_title(value)


class MenuUpdate(_MenuFields):
    """Partial update; omitted fields are left alone.

    `parent_id: null` moves the item to the top level, `image_media_id: null`
    removes its picture, and `link: null` or `icon: null` clears that field.
    `title` and `description` change the wording in the request language only.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=MENU_TITLE_MAX_LENGTH
    )
    description: str | None = None
    icon: str | None = Field(default=None, max_length=MENU_ICON_MAX_LENGTH)
    link: str | None = Field(
        default=None, max_length=MENU_LINK_MAX_LENGTH, description=LINK_DESCRIPTION
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    menu_category_id: uuid.UUID | None = Field(
        default=None,
        description="Move the item to another navigation. Refused while it "
        "has child items; its parent, if it keeps one, must be there too.",
    )
    parent_id: uuid.UUID | None = None
    sort_order: int | None = Field(default=None, ge=0)
    status: MenuStatus | None = None

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None


class MenuImageChoice(BaseModel):
    """An image already in the media library, to be a menu item's picture."""

    media_id: uuid.UUID = Field(
        description="A live library image within the reach of your "
        "`media.view` grant: from `GET /media/picker?accept=image`."
    )


class MenuMove(BaseModel):
    """Re-parent an item on its own, without touching anything else."""

    parent_id: uuid.UUID | None = Field(
        default=None, description="Null moves the item to the top level."
    )


class MenuReorder(BaseModel):
    """Every sibling's id, in the order they should appear."""

    ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Every live sibling item's id, this one included, in the "
        "desired order.",
    )

    @field_validator("ids")
    @classmethod
    def _no_duplicates(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(ids)) != len(ids):
            # Translated through `validation.ids_repeated`.
            raise PydanticCustomError("ids_repeated", "An id is listed twice.")
        return ids


# -- Responses ------------------------------------------------------------


class _LocalizedMenu(BaseModel):
    """Swaps the stored title and description for the reader's language.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedMenu":
        self.title = lookup_or(menu_label_key(self.id), self.title) or self.title
        fields = type(self).model_fields
        if "description" in fields:
            self.description = lookup_or(  # type: ignore[attr-defined]
                menu_label_key(self.id, "description"),
                self.description,  # type: ignore[attr-defined]
            )
        if "status_label" in fields:
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class MenuRead(_LocalizedMenu):
    """A menu item as the admin panel edits it."""

    description: str | None
    icon: str | None
    link: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The picture's library file: title, alternative text, size."
    )
    menu_category_id: uuid.UUID
    menu_category: CategorySummary = Field(description="The navigation it is in.")
    parent_id: uuid.UUID | None
    sort_order: int
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    is_root: bool
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class MenuSummary(_LocalizedMenu):
    """Compact form, for children, siblings and breadcrumbs."""

    icon: str | None
    link: str | None
    image: str | None
    menu_category_id: uuid.UUID
    parent_id: uuid.UUID | None
    sort_order: int
    status: str
    status_label: str = ""


class MenuPublicNode(_LocalizedMenu):
    """One item with the items under it, as the website renders it.

    No status (the website only ever sees active items) and no audit trail.
    """

    description: str | None
    icon: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    link: str | None
    parent_id: uuid.UUID | None
    sort_order: int
    children: list["MenuPublicNode"] = Field(default_factory=list)


class MenuNode(MenuPublicNode):
    """One item with its descendants, inactive ones included, for the admin."""

    status: str
    status_label: str = ""
    children: list["MenuNode"] = Field(default_factory=list)  # type: ignore[assignment]


MenuPublicNode.model_rebuild()
MenuNode.model_rebuild()
