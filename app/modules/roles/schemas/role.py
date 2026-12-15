"""Request and response schemas for roles."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.constants import SLUG_MAX_LENGTH
from app.core.i18n import lookup_or
from app.modules.roles.constants import (
    MAX_ROLE_LEVEL,
    MIN_ROLE_LEVEL,
    ROLE_NAME_MAX_LENGTH,
    role_label_key,
)


def _clean_name(value: str) -> str:
    name = " ".join(value.split())

    if not name:
        # Translated through `validation.name_blank`.
        raise PydanticCustomError("name_blank", "The name cannot be blank.")

    return name


class RoleCreate(BaseModel):
    """Payload for creating a role. `slug` is optional: left out, it is
    derived from the name.

    `name` and `description` are taken to be in the request language and
    stored as that language's translation of the role's labels.
    """

    name: str = Field(
        min_length=1,
        max_length=ROLE_NAME_MAX_LENGTH,
        description="Display name, e.g. `Site Manager`.",
        examples=["Site Manager"],
    )
    description: str | None = Field(default=None, description="What this role is for.")
    level: int = Field(
        default=MIN_ROLE_LEVEL,
        ge=MIN_ROLE_LEVEL,
        le=MAX_ROLE_LEVEL,
        description="Privilege ordering; higher outranks lower.",
    )
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=SLUG_MAX_LENGTH,
        description="Optional; generated from the name when left out.",
    )

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return _clean_name(value)


class RoleUpdate(BaseModel):
    """Partial update. Omitted fields are left untouched.

    Renaming a role changes only its display name, in the request language.
    `slug` changes the identifier itself - allowed for a custom role only:
    the built-in roles' slugs are what the code checks for (`customer`,
    `super-admin`, ...).
    """

    name: str | None = Field(
        default=None, min_length=1, max_length=ROLE_NAME_MAX_LENGTH
    )
    description: str | None = None
    level: int | None = Field(default=None, ge=MIN_ROLE_LEVEL, le=MAX_ROLE_LEVEL)
    slug: str | None = Field(default=None, min_length=1, max_length=SLUG_MAX_LENGTH)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str | None) -> str | None:
        return _clean_name(value) if value is not None else None


class _LocalizedRole(BaseModel):
    """Swaps the stored name for the reader's language on the way out.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    name: str
    slug: str

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedRole":
        self.name = lookup_or(role_label_key(self.slug), self.name) or self.name
        if hasattr(self, "description"):
            self.description = lookup_or(  # type: ignore[attr-defined]
                role_label_key(self.slug, "description"),
                self.description,  # type: ignore[attr-defined]
            )
        return self


class RoleRead(_LocalizedRole):
    """A role as returned by the API."""

    id: uuid.UUID
    description: str | None
    level: int
    is_system: bool
    created_at: datetime
    updated_at: datetime


class RoleSummary(_LocalizedRole):
    """Compact form for embedding in user payloads and pickers."""

    id: uuid.UUID
    level: int
