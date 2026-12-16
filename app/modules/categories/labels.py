"""A category's and a category type's name as the reader sees it.

The `translations` table holds each name and description per language; the
row's own columns are the fallback. Exceptions render at once and use the
`*_name` helpers. Activity entries are stored and rendered again for each
reader, so they keep the key, through the `*_label` helpers.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.categories.constants import (
    category_label_key,
    category_type_label_key,
)

if TYPE_CHECKING:
    from app.modules.categories.models.category import Category
    from app.modules.categories.models.category_type import CategoryType


def category_name(category: "Category") -> str:
    """The category's name in the request language."""
    return lookup_or(category_label_key(category.slug), category.name) or category.name


def category_label(category: "Category") -> Message:
    """The category's name for a message that is stored and read again later."""
    return Message.label(category_label_key(category.slug), category.name)


def category_type_name(category_type: "CategoryType") -> str:
    """The category type's name in the request language."""
    return (
        lookup_or(category_type_label_key(category_type.slug), category_type.name)
        or category_type.name
    )


def category_type_label(category_type: "CategoryType") -> Message:
    """The category type's name for a stored message."""
    return Message.label(
        category_type_label_key(category_type.slug), category_type.name
    )
