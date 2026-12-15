"""Request and response schemas for users."""

import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.constants import Language
from app.core.security import BCRYPT_MAX_BYTES, password_byte_length
from app.modules.roles.schemas.role import RoleSummary
from app.modules.users.constants import (
    NAME_MAX_LENGTH,
    PHONE_MAX_LENGTH,
    PROVIDER_USER_ID_MAX_LENGTH,
    AuthProvider,
    UserStatus,
    normalize_email,
    normalize_phone,
    status_label,
)
from app.shared.schemas.types import Email

MIN_PASSWORD_LENGTH = 8


def validate_password(value: str) -> str:
    """Shared by every schema that accepts a password, including resets.

    Errors are translated through `validation.password_too_short` and
    `validation.password_too_long`.
    """
    if len(value) < MIN_PASSWORD_LENGTH:
        raise PydanticCustomError(
            "password_too_short",
            "Password must be at least {min_length} characters.",
            {"min_length": MIN_PASSWORD_LENGTH},
        )

    # bcrypt ignores anything past 72 bytes, which would let two different
    # passwords open the same account. Refuse rather than truncate.
    if password_byte_length(value) > BCRYPT_MAX_BYTES:
        raise PydanticCustomError(
            "password_too_long",
            "Password must be at most {max_bytes} bytes.",
            {"max_bytes": BCRYPT_MAX_BYTES},
        )

    return value


def _validate_phone(value: str | None) -> str | None:
    return normalize_phone(value) if value else None


def _validate_email(value: str | None) -> str | None:
    return normalize_email(value) if value else None


class UserBase(BaseModel):
    first_name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    last_name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH)
    avatar_url: str | None = None
    bio: str | None = None
    language: Language = Language.EN


class UserCreate(UserBase):
    """Payload for creating a user.

    Either `email` or `phone` is required - both are accepted, and either can
    then be used to sign in.
    """

    email: Email | None = Field(default=None, examples=["jane@example.com"])
    phone: str | None = Field(
        default=None,
        max_length=PHONE_MAX_LENGTH,
        description="Local or international format; stored as E.164.",
        examples=["+8801712345678", "01712345678"],
    )
    password: str | None = Field(
        default=None,
        description="Optional: omit for an account that only uses social login.",
    )
    status: UserStatus = UserStatus.PENDING
    role_ids: list[uuid.UUID] = Field(default_factory=list)
    is_public: bool = Field(
        default=False,
        description="Show this profile publicly.",
    )

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _validate_email(value)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return _validate_phone(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str | None) -> str | None:
        return validate_password(value) if value is not None else None

    @model_validator(mode="after")
    def require_an_identifier(self) -> Self:
        if not self.email and not self.phone:
            raise PydanticCustomError(
                "identifier_required",
                "An email address or a phone number is required.",
            )
        return self


class UserUpdate(BaseModel):
    """Partial update. Passwords change through their own endpoint."""

    first_name: str | None = Field(
        default=None, min_length=1, max_length=NAME_MAX_LENGTH
    )
    last_name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH)
    email: Email | None = None
    phone: str | None = Field(default=None, max_length=PHONE_MAX_LENGTH)
    avatar_url: str | None = None
    bio: str | None = None
    language: Language | None = None
    status: UserStatus | None = None
    is_public: bool | None = Field(
        default=None,
        description="Show this profile publicly.",
    )

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _validate_email(value)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return _validate_phone(value)


class MyProfileUpdate(BaseModel):
    """Partial self-update for `PATCH /auth/me`.

    Deliberately its own schema rather than reusing `UserUpdate`: this is the
    one every signed-in user can call on themselves regardless of role, so
    `status` and anything else admin-only must never end up here just because
    a field got added to `UserUpdate` later.
    """

    first_name: str | None = Field(
        default=None, min_length=1, max_length=NAME_MAX_LENGTH
    )
    last_name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH)
    email: Email | None = None
    phone: str | None = Field(default=None, max_length=PHONE_MAX_LENGTH)
    avatar_url: str | None = None
    bio: str | None = None
    language: Language | None = None

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _validate_email(value)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return _validate_phone(value)


class PasswordSet(BaseModel):
    """Set or replace a password.

    `current_password` may be omitted only for an account that has none yet,
    such as one created through Google.
    """

    current_password: str | None = None
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class UserIdentityRead(BaseModel):
    """A linked social account."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    provider_user_id: str
    email: str | None
    created_at: datetime


class UserRead(BaseModel):
    """A user as returned by the API. Never includes the password hash."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    phone: str | None
    first_name: str
    last_name: str | None
    full_name: str
    avatar_url: str | None
    bio: str | None
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    language: str
    email_verified: bool
    phone_verified: bool
    has_password: bool
    #: Which provider the account arrived through, if any. The provider's own
    #: identifiers are in `identities` rather than repeated here.
    social_provider: str | None
    is_social_login: bool
    is_public: bool
    last_login_at: datetime | None
    roles: list[RoleSummary]
    #: Every permission code the roles above add up to. Only populated for the
    #: signed-in user's own view - sign-in and `GET /auth/me`, see `for_self`.
    #: Everywhere else `UserRead` is used this stays the empty default, since
    #: the caller isn't asking "what can I do", just "who is this user".
    permissions: list[str] = Field(default_factory=list)
    #: The scope each of those reaches (`own` / `assigned` / `all`), populated
    #: alongside them - so a client can tell a narrow `user.view` (their own
    #: account) from an administrator's (every account). Not read
    #: off the model, which has a property of the same name.
    permission_scopes: dict[str, str] = Field(
        default_factory=dict, validation_alias="own_permission_scopes"
    )
    identities: list[UserIdentityRead]
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _localize(self) -> "UserRead":
        self.status_label = status_label(self.status).render()
        return self

    @classmethod
    def for_self(cls, user: Any) -> "UserRead":
        """The signed-in user's own view: what they may do, and how far."""
        data = cls.model_validate(user)
        data.permissions = sorted(user.permission_codes)
        data.permission_scopes = {
            code: str(scope) for code, scope in sorted(user.permission_scopes.items())
        }
        return data


class UserSummary(BaseModel):
    """Compact form for lists and embedding."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    phone: str | None
    full_name: str
    avatar_url: str | None
    status: str
    status_label: str = ""

    @model_validator(mode="after")
    def _localize(self) -> "UserSummary":
        self.status_label = status_label(self.status).render()
        return self


class UserRoleAssignment(BaseModel):
    """Roles to grant, revoke, or set as the complete list."""

    role_ids: list[uuid.UUID] = Field(min_length=1)


class SocialLogin(BaseModel):
    """Identity handed back by Google or Facebook.

    The caller is responsible for having verified this with the provider. The
    OAuth endpoints do that themselves and fill this in from what the provider
    actually returned; a backend posting to `/auth/social` directly is
    asserting it has done the same.
    """

    provider: AuthProvider = Field(examples=["google", "facebook"])
    provider_user_id: str = Field(
        min_length=1,
        max_length=PROVIDER_USER_ID_MAX_LENGTH,
        description="The provider's stable identifier for this account.",
    )
    email: Email | None = None
    first_name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH)
    last_name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH)
    avatar_url: str | None = None
    email_verified: bool = Field(
        default=True,
        description=(
            "Whether the provider states this address is verified. An "
            "unverified address is never linked to an existing account: "
            "anyone can put any address on a profile, and linking on that "
            "basis would be account takeover."
        ),
    )

    @field_validator("provider")
    @classmethod
    def check_provider_is_social(cls, value: AuthProvider) -> AuthProvider:
        if value is AuthProvider.PASSWORD:
            raise PydanticCustomError(
                "provider_not_social", "`password` is not a social provider."
            )
        return value

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _validate_email(value)


class IdentifierLookup(BaseModel):
    """A sign-in identifier: either an email address or a phone number."""

    identifier: str = Field(
        min_length=1,
        description="Email address or phone number.",
        examples=["jane@example.com", "+8801712345678"],
    )

    def normalized(self) -> dict[str, Any]:
        return {"identifier": self.identifier.strip()}
