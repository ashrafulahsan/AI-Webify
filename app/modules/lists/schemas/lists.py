"""Schemas for the lists themselves: the overview and the website's tree."""

import uuid
from typing import Any

from pydantic import BaseModel, Field

from app.modules.categories.schemas.category import CategorySummary
from app.modules.lists.schemas.list_field import ListFieldPublic
from app.modules.lists.schemas.list_item import ListItemPublic


class ListSummary(CategorySummary):
    """One list - a category of the List Category type - with what it holds."""

    description: str | None
    field_count: int = Field(description="Live fields on its form.")
    item_count: int = Field(description="Live items, active or not.")


class ListPublicNode(BaseModel):
    """One list on the website: itself, its form, its items, its sublists.

    `fields` is the form's shape, useful even for a field no item has
    answered yet; `items` carry their answers by key. Unpaginated by design:
    a list is bounded content (an FAQ, a team), the same as a menu.
    """

    id: uuid.UUID
    name: str = Field(description="In the request language.")
    slug: str
    description: str | None
    image: str | None = Field(description="The category's picture, if it has one.")
    custom_fields: dict[str, Any] = Field(
        default_factory=dict,
        description="The category's own custom fields as `{field_key: value}`.",
    )
    fields: list[ListFieldPublic] = Field(default_factory=list)
    items: list[ListItemPublic] = Field(default_factory=list)
    children: list["ListPublicNode"] = Field(default_factory=list)


ListPublicNode.model_rebuild()
