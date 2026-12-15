"""Request and response schemas for authentication."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import Message
from app.modules.auth.constants import BEARER_SCHEME, SignInPortal
from app.modules.users.schemas.user import UserRead, validate_password


class LoginRequest(BaseModel):
    """Sign in with a password.

    `identifier` is whichever credential the user has: an email address or a
    phone number. Which one it is is worked out from the value, so the client
    only needs one field.
    """

    identifier: str = Field(
        min_length=1,
        max_length=255,
        description="Email address or phone number.",
        examples=["customer@webify.example.com", "01700000005"],
    )
    password: str = Field(min_length=1, examples=["WebifyDemo#2026"])
    portal: SignInPortal | None = Field(
        default=None,
        description=(
            "The sign-in page this comes from. `admin` refuses customer-only "
            "accounts, `app` refuses accounts without the customer role "
            "(403 `WRONG_PORTAL`). Leave it out to accept any account."
        ),
    )


class RefreshRequest(BaseModel):
    """Exchange a refresh token for a new pair."""

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    """End one session.

    The refresh token identifies which session to end. Without it the access
    token alone cannot say which of a user's devices is signing out.
    """

    refresh_token: str = Field(min_length=1)
    sign_out_device: bool = Field(
        default=False,
        description=(
            "Also end every other session on the same device - signing the "
            "browser out, not just this token. What frees a customer account "
            "for another device under the one-device-at-a-time rule."
        ),
    )


class ForgotPasswordRequest(BaseModel):
    """Ask for a reset link.

    Takes the same identifier as sign-in, so someone who registered with a
    phone number does not have to remember whether they also gave an address.
    """

    identifier: str = Field(
        min_length=1,
        max_length=255,
        description="Email address or phone number.",
        examples=["customer@webify.example.com", "01700000005"],
    )


class RegisterRequest(BaseModel):
    """Someone signing up to build their website.

    No role or status: the account is always a customer, starting `pending`.
    """

    full_name: str = Field(min_length=1, max_length=200, examples=["Jane Doe"])
    identifier: str = Field(
        min_length=3,
        max_length=255,
        description="Email address or phone number; either signs in later.",
        examples=["jane@example.com", "01712345678"],
    )
    password: str = Field(examples=["a-strong-passphrase"])

    @field_validator("full_name", "identifier")
    @classmethod
    def check_not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            # Translated through `validation.missing`, like an absent field.
            raise PydanticCustomError("missing", "This field is required.")
        return value

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class VerifyResetOtpRequest(BaseModel):
    """Exchange the emailed one-time code for a reset token."""

    identifier: str = Field(
        min_length=1,
        max_length=255,
        description="The same email address the code was requested with.",
        examples=["customer@webify.example.com"],
    )
    otp: str = Field(
        min_length=4,
        max_length=12,
        pattern=r"^\s*\d+\s*$",
        description="The code from the email.",
        examples=["482913"],
    )


class ResetOtpVerified(BaseModel):
    """A reset token to pass to `POST /auth/reset-password`."""

    reset_token: str


class ResetPasswordRequest(BaseModel):
    """Spend a reset link and set a new password."""

    token: str = Field(min_length=1, description="The token from the reset link.")
    new_password: str = Field(examples=["a-new-passphrase"])

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class ResetTokenCheck(BaseModel):
    """Check a token before showing the form behind it."""

    token: str = Field(min_length=1)


class ResetTokenStatus(BaseModel):
    """Whether a reset link is still worth showing a form for."""

    valid: bool
    #: Present only when valid, and partly hidden. Enough for the page to say
    #: whose password is being reset without naming the account to whoever
    #: happens to hold the link.
    masked_identifier: str | None = None


class ChangePasswordRequest(BaseModel):
    """Change your own password while signed in."""

    current_password: str | None = Field(
        default=None,
        description=(
            "Required when the account already has a password. An account "
            "created through Google has none, and can set its first without."
        ),
    )
    new_password: str
    sign_out_other_sessions: bool = Field(
        default=True,
        description="End every other session. Leave on unless you know why not.",
    )

    @field_validator("new_password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_password(value)


class PasswordChanged(BaseModel):
    """The outcome of changing your own password."""

    sessions_ended: int
    tokens: "TokenPair | None" = Field(
        default=None,
        description=(
            "A replacement pair. The change retires every token the account "
            "held, including the one that made this request, so a client that "
            "wants to stay signed in should swap to these."
        ),
    )


class TokenPair(BaseModel):
    """What a successful sign-in returns."""

    access_token: str
    refresh_token: str
    token_type: str = Field(
        default=BEARER_SCHEME, description="Always `Bearer`, per RFC 6750."
    )
    expires_in: int = Field(
        description="Seconds until the access token expires.", examples=[1800]
    )
    expires_at: datetime = Field(description="When the access token expires, in UTC.")
    refresh_expires_at: datetime = Field(
        description="When the refresh token expires, in UTC."
    )


class AuthenticatedUser(BaseModel):
    """Tokens plus the account they belong to.

    The user comes back with the tokens so a client can render the signed-in
    state without a second round trip.
    """

    user: UserRead
    tokens: TokenPair
    roles: list[str] = Field(description="Slugs of every role held.")
    permissions: list[str] = Field(
        description="Every permission code the roles add up to."
    )
    permission_scopes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "The scope each of those permissions reaches - `own`, `assigned` "
            "or `all` - at the widest any role grants it."
        ),
    )


class SessionRead(BaseModel):
    """One signed-in session, as shown to the user it belongs to."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoked_reason: str | None
    revoked_reason_label: str | None = Field(
        default=None, description="Why it ended, in the request language."
    )
    user_agent: str | None
    ip_address: str | None
    is_active: bool

    @model_validator(mode="after")
    def _localize(self) -> "SessionRead":
        if self.revoked_reason:
            self.revoked_reason_label = Message(
                f"labels.revocation_reason.{self.revoked_reason}"
            ).render()
        return self


class SessionContext(BaseModel):
    """Where a sign-in came from, recorded against the session it creates."""

    user_agent: str | None = None
    ip_address: str | None = None
    #: The id the client sends in `X-Device-Id`, if any - see `UserDevice`.
    device_id: str | None = None
    #: What the client sends in `X-Device-Signature`: the machine's traits.
    device_signature: str | None = None


class DeviceRead(BaseModel):
    """One device the account has signed in from, as its owner sees it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    #: "Windows computer (Chrome)", from the User-Agent, in the request
    #: language.
    name: str
    #: `mobile` or `desktop`.
    kind: str
    kind_label: str = ""
    user_agent: str | None
    ip_address: str | None
    #: The first sign-in from it.
    created_at: datetime
    last_login_at: datetime
    last_seen_at: datetime
    #: Holds a live session now.
    signed_in: bool = False
    #: The device this request came from.
    is_current: bool = False

    @model_validator(mode="after")
    def _localize(self) -> "DeviceRead":
        # Imported here: the device service imports these schemas.
        from app.modules.auth.services.devices import describe

        self.name = describe(self.user_agent)[0]
        self.kind_label = Message(f"labels.device_kind.{self.kind}").render()
        return self


class DeviceList(BaseModel):
    """The account's devices, and the rules they're held to."""

    #: Most devices the account may use; null when there's no limit (staff,
    #: or a limit of 0).
    device_limit: int | None
    #: Whether the account may be signed in on one device at a time only.
    single_session: bool
    devices: list[DeviceRead]


# `PasswordChanged` names `TokenPair` before it is defined.
PasswordChanged.model_rebuild()
