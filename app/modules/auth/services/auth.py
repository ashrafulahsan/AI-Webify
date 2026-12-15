"""Business logic for authentication: signing in, refreshing and signing out."""

import logging
import uuid

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import ErrorCode, TokenType
from app.core.context import get_request_context
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    UnauthorizedException,
    validation_message,
)
from app.core.i18n import Message, Text
from app.core.security import (
    TokenClaims,
    TokenError,
    TokenExpiredError,
    create_access_token,
    create_refresh_token,
    decode_token,
    dummy_verify,
    token_fingerprint,
    verify_password,
)
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.auth.constants import (
    INVALID_CREDENTIALS_KEY,
    WRONG_PORTAL_KEYS,
    RevocationReason,
    SignInPortal,
    portal_label,
)
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.repositories.refresh_token import RefreshTokenRepository
from app.modules.auth.schemas.auth import (
    AuthenticatedUser,
    LoginRequest,
    RegisterRequest,
    SessionContext,
    TokenPair,
)
from app.modules.auth.services.devices import DeviceService
from app.modules.roles.constants import SystemRole
from app.modules.users.constants import (
    IdentifierType,
    UserStatus,
    identifier_type,
    status_label,
)
from app.modules.users.models.user import User
from app.modules.users.repositories.user import UserRepository
from app.modules.users.schemas.user import SocialLogin, UserCreate, UserRead
from app.modules.users.services.user import UserService
from app.shared.services.activity_log_service import ActivityLogService
from app.shared.utils.dates import utc_now

logger = logging.getLogger(__name__)

SECONDS_PER_MINUTE = 60


class AuthService:
    """Issues, renews and revokes the tokens that represent a signed-in user."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.tokens = RefreshTokenRepository(session)
        self.devices = DeviceService(session)
        self.activity = ActivityLogService(session, ActivityModule.AUTH)

    # -- Signing in -----------------------------------------------------

    async def register(
        self, payload: RegisterRequest, context: SessionContext | None = None
    ) -> AuthenticatedUser:
        """Create a customer account and sign it in.

        Starts `pending`: it can sign in straight away and becomes `active`
        once its email or phone is verified. The role is always customer.
        """
        first_name, _, last_name = payload.full_name.partition(" ")
        by_email = identifier_type(payload.identifier) is IdentifierType.EMAIL

        try:
            account = UserCreate(
                email=payload.identifier if by_email else None,
                phone=None if by_email else payload.identifier,
                password=payload.password,
                first_name=first_name,
                last_name=last_name or None,
                status=UserStatus.PENDING,
            )
        except ValidationError as error:
            first = error.errors()[0]
            raise BadRequestException(
                validation_message(first.get("type"), first.get("ctx"))
            ) from None

        try:
            user = await UserService(self.session).create(account)
        except ConflictException:
            raise ConflictException(
                Message(
                    "auth.register_email_taken"
                    if by_email
                    else "auth.register_phone_taken"
                )
            ) from None

        logger.info("User %s signed up", user.id)

        # Same session a returning user gets: device admission, tokens, log.
        return await self.login(
            LoginRequest(identifier=payload.identifier, password=payload.password),
            context,
        )

    async def login(
        self, payload: LoginRequest, context: SessionContext | None = None
    ) -> AuthenticatedUser:
        """Verify a password and open a session.

        Accepts an email address or a phone number in the same field; the
        repository works out which was given.
        """
        user = await self.users.get_by_identifier(payload.identifier)

        if user is None:
            # Still pay for a hash, so a missing account is not measurably
            # faster to reject than a wrong password.
            dummy_verify(payload.password)
            await self._record_refusal(
                Message("activity.auth.login_unknown", identifier=payload.identifier)
            )
            raise UnauthorizedException(Message(INVALID_CREDENTIALS_KEY))

        if not verify_password(payload.password, user.password_hash):
            logger.info("Failed sign-in for user %s", user.id)
            await self._record_refusal(
                Message(
                    "activity.auth.login_wrong_password",
                    identifier=payload.identifier,
                ),
                user=user,
            )
            raise UnauthorizedException(Message(INVALID_CREDENTIALS_KEY))

        # Only once the password is proven, so account state never leaks to
        # someone who could not sign in anyway.
        try:
            self._guard_can_sign_in(user)
        except (ForbiddenException, UnauthorizedException):
            await self._record_refusal(
                Message("activity.auth.login_status", status=status_label(user.status)),
                user=user,
            )
            raise

        # Before the device rules, so a refused page takes no device slot.
        try:
            self._guard_portal(user, payload.portal)
        except ForbiddenException:
            await self._record_refusal(
                Message(
                    "activity.auth.login_wrong_portal",
                    portal=portal_label(payload.portal),
                ),
                user=user,
            )
            raise

        # The device rules: a customer signs in on a limited number of
        # devices, and on one at a time - when the deployment says so.
        try:
            device = await self.devices.admit(user, context)
        except ConflictException as refused:
            await self._record_refusal(
                Message("activity.auth.login_refused", reason=refused.text),
                user=user,
            )
            raise

        await self.users.update(user, last_login_at=utc_now())
        pair = await self._issue_tokens(user, context, device_id=device.id)

        await self.activity.record(
            ActivityAction.LOGIN,
            entity=user,
            description=Message("activity.auth.login", name=user.full_name),
            actor=user,
            new_values={"identifier": payload.identifier, "method": "password"},
        )
        await self.session.commit()

        logger.info("User %s signed in", user.id)
        return self._authenticated(user, pair)

    async def social_login(
        self,
        payload: SocialLogin,
        context: SessionContext | None = None,
        *,
        portal: SignInPortal | None = None,
    ) -> tuple[AuthenticatedUser, bool]:
        """Open a session from a verified Google or Facebook identity.

        The provider's token must already have been validated with the
        provider - this trusts what it is handed. Returns the session and
        whether the account was created by this sign-in.

        No password is involved, which is the point: an account created this
        way has none until the user sets one.
        """
        user, created = await UserService(self.session).resolve_social_login(payload)
        provider = Message(f"labels.auth_provider.{payload.provider.value}")

        try:
            self._guard_can_sign_in(user)
        except (ForbiddenException, UnauthorizedException):
            await self._record_refusal(
                Message(
                    "activity.auth.social_login_status",
                    provider=provider,
                    status=status_label(user.status),
                ),
                user=user,
                action=ActivityAction.SOCIAL_LOGIN,
            )
            raise

        try:
            self._guard_portal(user, portal)
        except ForbiddenException:
            await self._record_refusal(
                Message(
                    "activity.auth.social_login_wrong_portal",
                    provider=provider,
                    portal=portal_label(portal),
                ),
                user=user,
                action=ActivityAction.SOCIAL_LOGIN,
            )
            raise

        try:
            device = await self.devices.admit(user, context)
        except ConflictException as refused:
            await self._record_refusal(
                Message(
                    "activity.auth.social_login_refused",
                    provider=provider,
                    reason=refused.text,
                ),
                user=user,
                action=ActivityAction.SOCIAL_LOGIN,
            )
            raise

        await self.users.update(user, last_login_at=utc_now())
        pair = await self._issue_tokens(user, context, device_id=device.id)

        await self.activity.record(
            ActivityAction.SOCIAL_LOGIN,
            entity=user,
            description=Message(
                (
                    "activity.auth.social_signup"
                    if created
                    else "activity.auth.social_login"
                ),
                name=user.full_name,
                provider=provider,
            ),
            actor=user,
            new_values={
                "provider": payload.provider.value,
                "account_created": created,
            },
        )
        await self.session.commit()

        logger.info("User %s signed in via %s", user.id, payload.provider.value)
        return self._authenticated(user, pair), created

    # -- Renewing -------------------------------------------------------

    async def refresh(
        self, refresh_token: str, context: SessionContext | None = None
    ) -> TokenPair:
        """Trade a refresh token for a fresh pair, retiring the old one.

        Rotation on every use means a stolen token has value only until the
        real client next refreshes, and it turns theft into something the
        server can notice - see the reuse branch below.
        """
        claims = self._decode(refresh_token, TokenType.REFRESH)
        stored = await self.tokens.get_by_fingerprint(token_fingerprint(refresh_token))

        if stored is None:
            # Correctly signed but no session behind it: the row was purged
            # long after expiry, or the token was never ours to begin with.
            raise UnauthorizedException(Message("auth.session_invalid"))

        if stored.revoked_reason == RevocationReason.ROTATED:
            # A rotated token was spent the moment it was used. Seeing it
            # again means two parties hold it, and there is no way to tell the
            # thief from the real user - so every session ends and the real
            # user signs in again.
            logger.warning(
                "Refresh token reuse detected for user %s, revoking all sessions",
                stored.user_id,
            )
            ended = await self.tokens.revoke_all_for_user(
                stored.user_id, RevocationReason.REUSE_DETECTED
            )
            # Recorded in this transaction rather than detached: the revoke
            # above is committed here too, so the entry describes something
            # that really happened.
            await self.activity.record_failure(
                ActivityAction.TOKEN_REFRESH,
                entity_type="User",
                entity_id=stored.user_id,
                description=Message("activity.auth.token_reuse"),
                new_values={
                    "reason": RevocationReason.REUSE_DETECTED,
                    "sessions_ended": ended,
                },
            )
            await self.session.commit()
            raise UnauthorizedException(Message("auth.session_ended_security"))

        if stored.is_revoked:
            # Ended some other way - a sign-out, or the account being closed.
            # Only rotation implies theft: a client retrying a refresh it had
            # already raced against its own logout is not an attack, and must
            # not cost the user every other device.
            raise UnauthorizedException(Message("auth.session_ended"))

        if stored.is_expired:
            raise UnauthorizedException(Message("auth.session_expired"))

        user = await self.users.get(claims.subject)
        if user is None:
            raise UnauthorizedException(Message("auth.session_invalid"))

        self._guard_can_sign_in(user)

        stored.revoke(RevocationReason.ROTATED)
        # The renewed session stays on its device; renewing marks it in use.
        pair = await self._issue_tokens(
            user, context or self._context_of(stored), device_id=stored.device_id
        )
        await self.devices.touch(stored.device_id, context)

        await self.activity.record(
            ActivityAction.TOKEN_REFRESH,
            entity=user,
            description=Message("activity.auth.token_refresh", name=user.full_name),
            actor=user,
        )
        await self.session.commit()

        return pair

    # -- Signing out ----------------------------------------------------

    async def logout(
        self, user_id: uuid.UUID, refresh_token: str, *, whole_device: bool = False
    ) -> None:
        """End one session - or, with `whole_device`, every session on its
        device.

        The token is looked up by digest rather than decoded, so a session can
        still be closed with a token that has already expired.

        Signing out of a session that is already closed is not an error - a
        client retrying a logout should not see a failure.
        """
        stored = await self.tokens.get_by_fingerprint(token_fingerprint(refresh_token))

        if stored is None or stored.user_id != user_id:
            # Either way there is nothing of this user's left to revoke.
            return

        stored.revoke(RevocationReason.LOGOUT)
        others = 0
        if whole_device:
            # A second sign-in in another tab leaves a second session on the
            # same device. Ending them all is what lets "sign out there
            # first" free a customer account for another device.
            await self.session.flush()
            others = await self.tokens.revoke_on_device(
                stored.device_id, RevocationReason.LOGOUT
            )

        await self.activity.record(
            ActivityAction.LOGOUT,
            entity_type="User",
            entity_id=user_id,
            description=Message(
                "activity.auth.logout_device"
                if whole_device
                else "activity.auth.logout_session"
            ),
            new_values={"sessions_ended": 1 + others},
        )
        await self.session.commit()

        logger.info("User %s signed out of one session", user_id)

    async def logout_everywhere(self, user_id: uuid.UUID) -> int:
        """End every session. Returns how many were open."""
        ended = await self.tokens.revoke_all_for_user(
            user_id, RevocationReason.LOGOUT_ALL
        )

        await self.activity.record(
            ActivityAction.LOGOUT,
            entity_type="User",
            entity_id=user_id,
            description=Message("activity.auth.logout_all", count=ended),
            new_values={"sessions_ended": ended, "scope": "all"},
        )
        await self.session.commit()

        logger.info("User %s signed out of %d sessions", user_id, ended)
        return ended

    async def _record_refusal(
        self,
        description: Text,
        *,
        user: User | None = None,
        action: ActivityAction = ActivityAction.LOGIN_FAILED,
    ) -> None:
        """Record a sign-in that was turned away.

        On its own session, because the caller is about to raise: the
        exception ends the request's transaction, and a refusal that
        disappears with it is exactly the entry an audit trail is kept for.
        """
        await ActivityLogService.record_detached(
            action,
            module=ActivityModule.AUTH,
            description=description,
            entity_type="User",
            entity_id=user.id if user else None,
            context=(
                get_request_context().with_actor(user)
                if user is not None
                else get_request_context()
            ),
        )

    async def list_sessions(
        self, user_id: uuid.UUID, *, active_only: bool = True
    ) -> list[RefreshToken]:
        return await self.tokens.list_for_user(user_id, active_only=active_only)

    # -- Verifying ------------------------------------------------------

    async def authenticate(self, access_token: str) -> User:
        """Resolve an access token to the user it belongs to.

        The user is loaded rather than reconstructed from claims, so roles and
        permissions are whatever they are right now. A token holds no
        authorization of its own; it only names its subject.
        """
        claims = self._decode(access_token, TokenType.ACCESS)

        # Soft-deleted users are filtered out by the repository, so a deleted
        # account stops authenticating without anyone revoking its tokens.
        user = await self.users.get(claims.subject)
        if user is None:
            raise UnauthorizedException(Message("auth.account_unavailable"))

        self._guard_can_sign_in(user)
        self._guard_not_superseded(user, claims)
        return user

    @staticmethod
    def _guard_not_superseded(user: User, claims: TokenClaims) -> None:
        """Refuse a token that predates the last password change.

        Revoking refresh tokens ends a session's ability to *renew*, but the
        access token it already holds keeps working until it expires. That is
        an acceptable gap for a sign-out, and not for a password reset, where
        the whole point is to lock someone out now rather than in half an
        hour.

        `iat` is whole seconds, so the cutoff is stored truncated to the
        second to match - see `truncate_to_second`. Comparing a whole-second
        `iat` against a cutoff carrying microseconds would reject the token
        issued by signing in immediately afterwards, which is the very next
        thing someone does after resetting a password.
        """
        if user.tokens_valid_from is None:
            return

        if claims.issued_at < user.tokens_valid_from:
            raise UnauthorizedException(Message("auth.password_changed_sign_in"))

    # -- Helpers --------------------------------------------------------

    def _decode(self, token: str, expected: TokenType) -> TokenClaims:
        """Decode a token, translating token errors into 401s."""
        try:
            return decode_token(token, expected)
        except TokenExpiredError as exc:
            raise UnauthorizedException(Message("auth.token_expired")) from exc
        except TokenError as exc:
            raise UnauthorizedException(Message("auth.token_invalid")) from exc

    async def issue_session(
        self, user: User, context: SessionContext | None = None
    ) -> TokenPair:
        """Open a session for a user whose identity is already established.

        Used after a password change, where the caller has just invalidated
        their own access token and needs a working one back. The device rules
        aren't applied: the caller is already signed in, on this device.
        """
        device = await self.devices.admit(user, context, enforce=False)
        pair = await self._issue_tokens(user, context, device_id=device.id)
        await self.session.commit()
        return pair

    async def _issue_tokens(
        self,
        user: User,
        context: SessionContext | None,
        *,
        device_id: uuid.UUID | None = None,
    ) -> TokenPair:
        """Mint a pair and record the refresh half as a session on `device_id`."""
        access_token, access_claims = create_access_token(user.id)
        refresh_token, refresh_claims = create_refresh_token(user.id)

        await self.tokens.issue(
            user.id,
            token_hash=token_fingerprint(refresh_token),
            token_id=refresh_claims.token_id,
            expires_at=refresh_claims.expires_at,
            user_agent=context.user_agent if context else None,
            ip_address=context.ip_address if context else None,
            device_id=device_id,
        )

        return TokenPair(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.access_token_expire_minutes * SECONDS_PER_MINUTE,
            expires_at=access_claims.expires_at,
            refresh_expires_at=refresh_claims.expires_at,
        )

    def _guard_can_sign_in(self, user: User) -> None:
        """Suspended and deactivated accounts hold no sessions."""
        if not user.can_sign_in:
            raise ForbiddenException(
                Message("auth.account_status_blocked", status=status_label(user.status))
            )

    @staticmethod
    def _guard_portal(user: User, portal: SignInPortal | None) -> None:
        """Refuse an account on the sign-in page it doesn't belong on.

        Admin panel: any role but customer - a staff member who also runs a
        site of their own is still staff. Customer app: the customer role.
        """
        if portal is None:
            return
        roles = user.role_slugs
        if portal is SignInPortal.ADMIN:
            allowed = bool(roles - {SystemRole.CUSTOMER})
        else:
            allowed = SystemRole.CUSTOMER in roles
        if not allowed:
            raise ForbiddenException(
                Message(WRONG_PORTAL_KEYS[portal]), error_code=ErrorCode.WRONG_PORTAL
            )

    @staticmethod
    def _context_of(stored: RefreshToken) -> SessionContext:
        """Carry a session's origin across a rotation, so it stays recognisable."""
        return SessionContext(
            user_agent=stored.user_agent, ip_address=stored.ip_address
        )

    @staticmethod
    def _authenticated(user: User, pair: TokenPair) -> AuthenticatedUser:
        # The signed-in user's own view, so a client has what it may do - and
        # how far - from the sign-in response alone, as from `/auth/me`.
        own = UserRead.for_self(user)
        return AuthenticatedUser(
            user=own,
            tokens=pair,
            roles=sorted(user.role_slugs),
            permissions=own.permissions,
            permission_scopes=own.permission_scopes,
        )
