"""Authentication endpoints: sign in, refresh, sign out."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.auth.constants import RESET_REQUESTED_KEY
from app.modules.auth.dependencies import CurrentUser, SessionContextDep
from app.modules.auth.schemas.auth import (
    AuthenticatedUser,
    ChangePasswordRequest,
    DeviceList,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    PasswordChanged,
    RefreshRequest,
    RegisterRequest,
    ResetOtpVerified,
    ResetPasswordRequest,
    ResetTokenCheck,
    ResetTokenStatus,
    SessionRead,
    TokenPair,
    VerifyResetOtpRequest,
)
from app.modules.auth.services.auth import AuthService
from app.modules.auth.services.devices import DeviceService
from app.modules.auth.services.password_reset import PasswordResetService
from app.modules.users.schemas.user import (
    MyProfileUpdate,
    UserRead,
    UserUpdate,
)
from app.modules.users.schemas.user_details import (
    MyDetailsUpdate,
    UserDetailsRead,
    UserDetailsUpdate,
)
from app.modules.users.services.user import UserService
from app.modules.users.services.user_details import UserDetailsService
from app.shared.access.markers import own_account, public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/login",
    dependencies=[public()],
    response_model=APIResponse[AuthenticatedUser],
    summary="Sign in with a password",
    description=(
        "`identifier` accepts an email address or a phone number, in any "
        "format - `01712345678` and `+8801712345678` reach the same account. "
        "Returns an access token for calling the API and a refresh token for "
        "keeping the session alive."
    ),
)
async def login(
    db: DbSession, payload: LoginRequest, context: SessionContextDep
) -> APIResponse[AuthenticatedUser]:
    result = await AuthService(db).login(payload, context)

    return success_response(data=result, message=Message("auth.signed_in"))


@router.post(
    "/register",
    dependencies=[public()],
    response_model=APIResponse[AuthenticatedUser],
    status_code=201,
    summary="Create a customer account",
    description=(
        "Website sign-up: full name, an email address or a phone number, and "
        "a password. Creates a customer account and signs it in, returning "
        "the same tokens as `/auth/login`. `409` if the email or phone is "
        "already registered."
    ),
    responses={409: {"description": "The email address or phone number is taken."}},
)
async def register(
    db: DbSession, payload: RegisterRequest, context: SessionContextDep
) -> APIResponse[AuthenticatedUser]:
    result = await AuthService(db).register(payload, context)

    return success_response(data=result, message=Message("auth.account_created"))


@router.post(
    "/refresh",
    dependencies=[public()],
    response_model=APIResponse[TokenPair],
    summary="Renew an expiring session",
    description=(
        "Returns a new pair and retires the token presented, so each refresh "
        "token works exactly once. Presenting a retired one ends every "
        "session on the account, on the assumption it was stolen."
    ),
)
async def refresh(
    db: DbSession, payload: RefreshRequest, context: SessionContextDep
) -> APIResponse[TokenPair]:
    tokens = await AuthService(db).refresh(payload.refresh_token, context)

    return success_response(data=tokens, message=Message("auth.session_renewed"))


@router.post(
    "/logout",
    dependencies=[own_account()],
    response_model=APIResponse[None],
    summary="Sign out of this session",
    description=(
        "Revokes the refresh token supplied. The access token is not "
        "revocable and stays usable until it expires, which is why its "
        "lifetime is short - clients should discard it on sign-out."
    ),
)
async def logout(
    db: DbSession, user: CurrentUser, payload: LogoutRequest
) -> APIResponse[None]:
    await AuthService(db).logout(
        user.id, payload.refresh_token, whole_device=payload.sign_out_device
    )

    return success_response(message=Message("auth.signed_out"))


@router.post(
    "/logout-all",
    dependencies=[own_account()],
    response_model=APIResponse[dict],
    summary="Sign out everywhere",
    description="Ends every session on the account, including this one.",
)
async def logout_all(db: DbSession, user: CurrentUser) -> APIResponse[dict]:
    ended = await AuthService(db).logout_everywhere(user.id)

    return success_response(
        data={"sessions_ended": ended}, message=Message("auth.signed_out_all")
    )


# -- Password recovery --------------------------------------------------


@router.post(
    "/forgot-password",
    dependencies=[public()],
    response_model=APIResponse[None],
    summary="Ask for a password reset code",
    description=(
        "Takes an email address or a phone number, and answers the same way "
        "whether or not an account exists. That is deliberate: a form open to "
        "the internet that behaved differently for a registered address would "
        "be a way to enumerate the platform's users.\n\n"
        "Requests are throttled per account, so this cannot be used to flood "
        "somebody else's inbox. The throttle is invisible in the response, for "
        "the same reason.\n\n"
        "**By email**, the message carries a 6-digit one-time code (valid 10 "
        "minutes, 5 tries) and a reset link. Exchange the code with "
        "`POST /auth/forgot-password/verify-otp`, then set the password with "
        "`POST /auth/reset-password`. **By phone**, SMS is not available yet."
    ),
)
async def forgot_password(
    db: DbSession, payload: ForgotPasswordRequest, context: SessionContextDep
) -> APIResponse[None]:
    await PasswordResetService(db).request(payload.identifier, context)

    return success_response(message=Message(RESET_REQUESTED_KEY))


@router.post(
    "/forgot-password/verify-otp",
    dependencies=[public()],
    response_model=APIResponse[ResetOtpVerified],
    summary="Exchange the emailed code for a reset token",
    description=(
        "Send the email address and the code from the password reset email. "
        "A correct code returns `reset_token`; pass it with the new password "
        "to `POST /auth/reset-password`.\n\n"
        "The code works once and for 10 minutes. After 5 wrong tries it stops "
        "working and a new one must be requested. Every failure returns the "
        "same `400`, so this cannot be used to discover accounts."
    ),
    responses={400: {"description": "The code is wrong, used or expired."}},
)
async def verify_reset_otp(
    db: DbSession, payload: VerifyResetOtpRequest
) -> APIResponse[ResetOtpVerified]:
    token = await PasswordResetService(db).verify_otp(payload.identifier, payload.otp)

    return success_response(
        data=ResetOtpVerified(reset_token=token), message=Message("auth.code_verified")
    )


@router.post(
    "/reset-password/verify",
    dependencies=[public()],
    response_model=APIResponse[ResetTokenStatus],
    summary="Check a reset link before using it",
    description=(
        "For the page behind the link, so it can say the link has expired "
        "before asking someone to think of a new password. Sent as a body "
        "rather than in the path, to keep the token out of access logs."
    ),
)
async def verify_reset_token(
    db: DbSession, payload: ResetTokenCheck
) -> APIResponse[ResetTokenStatus]:
    status_ = await PasswordResetService(db).check(payload.token)

    return success_response(data=status_, message=Message("auth.reset_link_checked"))


@router.post(
    "/reset-password",
    dependencies=[public()],
    response_model=APIResponse[None],
    summary="Set a new password with a reset link",
    description=(
        "Each link works exactly once, and asking for a new one retires any "
        "still outstanding.\n\n"
        "A successful reset **ends every session on the account**. A reset "
        "usually follows a compromise, so whoever prompted it should not keep "
        "their access. Signing in again afterwards is expected."
    ),
)
async def reset_password(
    db: DbSession, payload: ResetPasswordRequest
) -> APIResponse[None]:
    await PasswordResetService(db).reset(payload.token, payload.new_password)

    return success_response(message=Message("auth.password_reset_done"))


@router.post(
    "/change-password",
    dependencies=[own_account()],
    response_model=APIResponse[PasswordChanged],
    summary="Change your own password",
    description=(
        "For someone already signed in, which is why no link is involved. "
        "`current_password` is required when the account has one; an account "
        "created through Google can set its first without.\n\n"
        "Every existing token is retired, **including the one that made this "
        "request** - a password change is usually prompted by a suspicion, and "
        "leaving the old access tokens working for the rest of their lifetime "
        "would defeat it. A replacement pair comes back in the response, so "
        "the client making the change stays signed in; swap to it."
    ),
)
async def change_password(
    db: DbSession,
    user: CurrentUser,
    payload: ChangePasswordRequest,
    context: SessionContextDep,
) -> APIResponse[PasswordChanged]:
    ended, tokens = await PasswordResetService(db).change_password(
        user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        sign_out_other_sessions=payload.sign_out_other_sessions,
        context=context,
    )

    return success_response(
        data=PasswordChanged(sessions_ended=ended, tokens=tokens),
        message=Message("auth.password_changed"),
    )


@router.get(
    "/me",
    dependencies=[own_account()],
    response_model=APIResponse[UserRead],
    summary="The signed-in user",
    description="Resolves the access token to its account, roles included.",
)
async def read_me(user: CurrentUser) -> APIResponse[UserRead]:
    return success_response(
        data=UserRead.for_self(user), message=Message("auth.profile_fetched")
    )


@router.patch(
    "/me",
    dependencies=[own_account()],
    response_model=APIResponse[UserRead],
    summary="Update your own basic information",
    description=(
        "Partial update - send only the fields to change. Available to every "
        "signed-in user regardless of role: there is no `status`, roles, or "
        "anything else admin-only here, only account basics (name, email, "
        "phone, avatar, bio, language). Email and phone still go through the "
        'same uniqueness and "keep at least one identifier" checks as an '
        "admin edit."
    ),
)
async def update_me(
    db: DbSession, user: CurrentUser, payload: MyProfileUpdate
) -> APIResponse[UserRead]:
    updated = await UserService(db).update(
        user.id, UserUpdate(**payload.model_dump(exclude_unset=True))
    )

    # The caller's own view, as from `GET /auth/me`: a client that stores
    # this as the signed-in user keeps what it may do, and how far.
    return success_response(
        data=UserRead.for_self(updated), message=Message("auth.profile_updated")
    )


@router.get(
    "/my-details",
    dependencies=[own_account()],
    response_model=APIResponse[UserDetailsRead | None],
    summary="Get your own extended profile details",
    description=(
        "The fields beyond the basics on `/auth/me` - address, education, "
        "social links, emergency contact, and so on - keyed off `user_id` to "
        "the `user_details` table. Returns `data: null` rather than a 404 "
        "when nothing has been filled in yet; that is the normal state for "
        "a new account, not an error."
    ),
)
async def read_my_details(
    db: DbSession, user: CurrentUser
) -> APIResponse[UserDetailsRead | None]:
    details = await UserDetailsService(db).get_optional(user.id)

    return success_response(
        data=UserDetailsRead.model_validate(details) if details else None,
        message=Message("auth.details_fetched" if details else "auth.details_empty"),
    )


@router.patch(
    "/my-details",
    dependencies=[own_account()],
    response_model=APIResponse[UserDetailsRead],
    summary="Update your own extended profile details",
    description=(
        "Partial update, create-on-first-use - there is no separate step to "
        "create the row before you can edit it. Available to every "
        "signed-in user regardless of role. `reporting_to` and `notes` are "
        "not here: both are set by an administrator, via `PATCH "
        "/users/{user_id}/details`, not by the person they describe."
    ),
)
async def update_my_details(
    db: DbSession, user: CurrentUser, payload: MyDetailsUpdate
) -> APIResponse[UserDetailsRead]:
    updated = await UserDetailsService(db).upsert(
        user.id, UserDetailsUpdate(**payload.model_dump(exclude_unset=True))
    )

    return success_response(
        data=UserDetailsRead.model_validate(updated),
        message=Message("auth.details_updated"),
    )


@router.get(
    "/sessions",
    dependencies=[own_account()],
    response_model=APIResponse[list[SessionRead]],
    summary="List your open sessions",
    description=(
        "One entry per device signed in, newest first. Pass "
        "`active_only=false` to include sessions already ended."
    ),
)
async def list_sessions(
    db: DbSession, user: CurrentUser, active_only: bool = True
) -> APIResponse[list[SessionRead]]:
    sessions = await AuthService(db).list_sessions(user.id, active_only=active_only)

    return success_response(
        data=[SessionRead.model_validate(item) for item in sessions],
        message=Message("auth.sessions_fetched"),
    )


# -- Devices --------------------------------------------------------------

DeviceId = Annotated[uuid.UUID, Path(description="One of your devices.")]


@router.get(
    "/devices",
    dependencies=[own_account()],
    response_model=APIResponse[DeviceList],
    summary="Your devices",
    description=(
        "Every device the account has signed in from, most recently used "
        "first - `is_current` is the one making this request (named by the "
        "`X-Device-Id` header, else its User-Agent), `signed_in` those "
        "holding a live session.\n\n"
        "Customer accounts are held to two rules from the environment: "
        "`device_limit` devices at most (`CUSTOMER_DEVICE_LIMIT`), and with "
        "`single_session` signed in on one at a time "
        "(`CUSTOMER_SINGLE_SESSION`). A sign-in that breaks either is refused "
        "with a `409` - `DEVICE_LIMIT_REACHED` or `SIGNED_IN_ELSEWHERE`. "
        "Staff accounts get `device_limit: null`, `single_session: false`."
    ),
)
async def list_devices(
    db: DbSession, user: CurrentUser, context: SessionContextDep
) -> APIResponse[DeviceList]:
    devices = await DeviceService(db).list_for(user, context)

    return success_response(data=devices, message=Message("auth.devices_fetched"))


@router.post(
    "/devices/{device_id}/logout",
    dependencies=[own_account()],
    response_model=APIResponse[dict],
    summary="Sign a device out",
    description=(
        "Ends its sessions; the device stays registered. Its access token "
        "lasts until it expires, like any sign-out."
    ),
)
async def sign_out_device(
    db: DbSession, user: CurrentUser, device_id: DeviceId
) -> APIResponse[dict]:
    ended = await DeviceService(db).sign_out(user, device_id)

    return success_response(
        data={"sessions_ended": ended}, message=Message("auth.device_signed_out")
    )


@router.delete(
    "/devices/{device_id}",
    dependencies=[own_account()],
    response_model=APIResponse[dict],
    summary="Remove a device",
    description=(
        "Forgets the device - freeing its slot under the device limit - and "
        "ends its sessions. Removing the device making the request signs it "
        "out too."
    ),
)
async def remove_device(
    db: DbSession, user: CurrentUser, device_id: DeviceId
) -> APIResponse[dict]:
    ended = await DeviceService(db).remove(user, device_id)

    return success_response(
        data={"sessions_ended": ended}, message=Message("auth.device_removed")
    )


@router.delete(
    "/devices",
    dependencies=[own_account()],
    response_model=APIResponse[dict],
    summary="Sign out and clear every device",
    description=(
        "Ends every session - this one included - and forgets every device. "
        "The next sign-in, from any device, starts the list afresh."
    ),
)
async def clear_devices(db: DbSession, user: CurrentUser) -> APIResponse[dict]:
    result = await DeviceService(db).clear(user)

    return success_response(data=result, message=Message("auth.devices_cleared"))
