"""Request and response schemas for permissions."""

import uuid
from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.permissions.constants import (
    PERMISSION_CODE_MAX_LENGTH,
    PERMISSION_CODE_PATTERN,
    PERMISSION_NAME_MAX_LENGTH,
    DataScope,
    display_description,
    display_name,
    resource_group_key,
)


def _validate_code(value: str) -> str:
    code = value.strip().lower()

    if not PERMISSION_CODE_PATTERN.match(code):
        # Translated through `validation.permission_code_invalid`.
        raise PydanticCustomError(
            "permission_code_invalid",
            "Permission codes must be lowercase `resource.action`.",
        )

    return code


class PermissionCreate(BaseModel):
    """Payload for adding a permission. Resource and action come from the code."""

    code: str = Field(
        max_length=PERMISSION_CODE_MAX_LENGTH,
        description="`resource.action` identifier.",
        examples=["user.view", "role.create"],
    )
    name: str | None = Field(
        default=None,
        max_length=PERMISSION_NAME_MAX_LENGTH,
        description=(
            "Label shown in the admin grid, in the request language. Derived "
            "from the code if omitted."
        ),
    )
    description: str | None = None

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        return _validate_code(value)


class PermissionUpdate(BaseModel):
    """Partial update. The code is immutable - authorization depends on it.

    `name` and `description` are the wording in the request language.
    """

    name: str | None = Field(default=None, max_length=PERMISSION_NAME_MAX_LENGTH)
    description: str | None = None


class _GrantableScopes(BaseModel):
    """The scopes a permission can be granted at, worked out from its code."""

    code: str

    @computed_field(  # type: ignore[prop-decorator]
        description=(
            "Scopes this permission can be granted at, narrowest first. Only "
            '`["all"]` means it has no owned or assigned records; only '
            '`["own"]` means it always acts on the caller\'s own records.'
        )
    )
    @property
    def scopes(self) -> list[DataScope]:
        # Imported here: the registry pulls in every module's models.
        from app.shared.access.registry import permission_scopes

        return list(permission_scopes(self.code))

    @computed_field(  # type: ignore[prop-decorator]
        description="Scope a new grant gets when none is asked for: the widest allowed."
    )
    @property
    def default_scope(self) -> DataScope:
        from app.shared.access.registry import default_scope

        return default_scope(self.code)


class PermissionRead(_GrantableScopes):
    """A permission as returned by the API, named in the request language."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    resource: str
    action: str
    name: str
    description: str | None
    is_system: bool
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _localize(self) -> "PermissionRead":
        self.name = display_name(self.code, self.name)
        self.description = display_description(self.code, self.description)
        return self


class PermissionSummary(_GrantableScopes):
    """Compact form for embedding in role payloads."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    resource: str
    action: str
    name: str

    @model_validator(mode="after")
    def _localize(self) -> "PermissionSummary":
        self.name = display_name(self.code, self.name)
        return self


class ResourcePermissions(BaseModel):
    """Every permission for one resource, for rendering a permission matrix."""

    resource: str
    label: str = Field(description="The resource's heading, in the request language.")
    permissions: list[PermissionSummary]

    @classmethod
    def build(
        cls, resource: str, permissions: list[PermissionSummary]
    ) -> "ResourcePermissions":
        return cls(
            resource=resource,
            label=lookup_or(resource_group_key(resource), resource) or resource,
            permissions=permissions,
        )


class RoleGrantSummary(PermissionSummary):
    """A permission as granted to a role, with the records it reaches."""

    scope: DataScope = Field(
        description="Which records the permission reaches for this role.",
    )


class RolePermissions(BaseModel):
    """The permissions currently granted to a role."""

    role_id: uuid.UUID
    role_slug: str
    count: int
    permissions: list[RoleGrantSummary]


class PermissionCodes(BaseModel):
    """Payload for granting, revoking or replacing a role's permissions."""

    codes: list[str] = Field(
        min_length=1,
        description="Permission codes to act on.",
        examples=[["user.view", "role.create"]],
    )

    @field_validator("codes")
    @classmethod
    def check_codes(cls, value: list[str]) -> list[str]:
        # Deduplicate while preserving order, so a repeated code is not an error.
        seen: dict[str, None] = {}
        for code in value:
            seen[_validate_code(code)] = None
        return list(seen)


class PermissionGrant(PermissionCodes):
    """Payload for granting or replacing permissions, optionally scoped.

    Scopes are optional so a client that predates them keeps working. A code
    given no scope is granted at `all` when new, and keeps whatever scope it
    already had when the role holds it - so re-saving an older admin grid
    never quietly widens a grant someone narrowed.
    """

    scope: DataScope | None = Field(
        default=None,
        description="Scope for every listed code that `scopes` does not name.",
    )
    scopes: dict[str, DataScope] = Field(
        default_factory=dict,
        description="Per-code scope, overriding `scope`.",
        examples=[{"user.view": "own", "activity_log.view": "own"}],
    )

    @field_validator("scopes")
    @classmethod
    def check_scope_codes(cls, value: dict[str, DataScope]) -> dict[str, DataScope]:
        return {_validate_code(code): scope for code, scope in value.items()}

    @model_validator(mode="after")
    def scopes_name_listed_codes(self) -> "PermissionGrant":
        stray = set(self.scopes) - set(self.codes)
        if stray:
            # Translated through `validation.scopes_codes_unlisted`.
            raise PydanticCustomError(
                "scopes_codes_unlisted",
                "`scopes` names code(s) missing from `codes`: {codes}",
                {"codes": ", ".join(sorted(stray))},
            )
        return self

    def requested_scopes(self) -> dict[str, DataScope]:
        """The scope asked for each code - only those that asked for one."""
        requested = {code: self.scope for code in self.codes if self.scope}
        requested.update(self.scopes)
        return requested


class DataScopeCatalogue(BaseModel):
    """What a grant's scope can be, and where narrowing it means anything."""

    scopes: list[DataScope] = Field(description="Every scope, widest last.")
    scope_labels: dict[str, str] = Field(
        default_factory=dict,
        description="Each scope's name, in the request language.",
    )
    scopable_resources: list[str] = Field(
        description=(
            "Resources whose grants may be `own` or `assigned`. Others can "
            "only be granted at `all`."
        )
    )
    resource_scopes: dict[str, list[DataScope]] = Field(
        default_factory=dict,
        description="Scopes each resource's permissions can be granted at.",
    )
    permission_scopes: dict[str, list[DataScope]] = Field(
        default_factory=dict,
        description=(
            "Scopes each permission can be granted at, narrowest first. "
            "Narrower than its resource's where the permission's routes need "
            "it: self-service codes are `own` only."
        ),
    )


class EndpointRead(BaseModel):
    """One endpoint, and what a caller needs to reach it."""

    group: str = Field(description="Swagger tag the endpoint is listed under.")
    method: str
    path: str
    summary: str
    access: str = Field(
        description="`permission`, `self_service`, `own_account` or `public`."
    )
    codes: list[str] = Field(
        description="Permission codes it requires; empty if it needs none."
    )


class PermissionCheck(BaseModel):
    """Result of asking whether a role holds a permission."""

    role_slug: str
    code: str
    granted: bool
    scope: DataScope | None = Field(
        default=None, description="The scope it is granted at; `null` if not held."
    )
