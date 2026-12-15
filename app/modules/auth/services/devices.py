"""Devices: which ones an account signs in from, and the rules for customers.

Two rules, both read from the environment and both for customer accounts
only (staff work from many machines and are never limited):

- `CUSTOMER_DEVICE_LIMIT` - a customer may use at most this many devices (0
  for no limit). A sign-in from a new device past it is refused until they
  remove one.
- `CUSTOMER_SINGLE_SESSION` - a customer may be signed in on one device at a
  time. A sign-in on any other device is refused while one holds a live
  session.

Devices are tracked for every account, so anyone can see where they've
signed in and remove a device - which ends its sessions and frees its slot.

A device is the machine, not the browser: one is recognised by the id its
browser keeps, or by the machine's signature (see `UserDevice`) - so another
browser or a private window on the same machine is the same device, and an
abandoned private window doesn't lock the customer out of their own machine.

A device's name ("Windows computer (Chrome)") is built from translated parts
- `labels.device.<kind>` and the `labels.device_name` template - so it reads
in the viewer's language; the row keeps the default-language rendering.
Two machines built alike (same system, screen, time zone and processor) can't
be told apart, and count as one.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import DEFAULT_LANGUAGE, ErrorCode, Language
from app.core.exceptions import ConflictException, NotFoundException
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import ActivityAction, ActivityModule
from app.modules.auth.constants import (
    DEVICE_LIMIT_KEY,
    DEVICE_NAME_MAX_LENGTH,
    DEVICE_RULED_ROLE,
    SIGNED_IN_ELSEWHERE_KEY,
    DeviceKind,
    RevocationReason,
)
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_device import UserDevice
from app.modules.auth.schemas.auth import DeviceList, DeviceRead, SessionContext
from app.modules.users.models.user import User
from app.shared.services.activity_log_service import ActivityLogService
from app.shared.utils.dates import utc_now


@dataclass(frozen=True)
class DevicePolicy:
    #: Most devices the account may use; None for any number.
    limit: int | None
    single_session: bool


NO_RULES = DevicePolicy(limit=None, single_session=False)


def device_key(context: SessionContext | None) -> str:
    """What a device is recognised by: the id it sends, else its User-Agent -
    stored as a SHA-256, so nothing a client chose is kept verbatim."""
    if context is not None and context.device_id:
        source = f"id:{context.device_id}"
    else:
        source = f"ua:{(context.user_agent if context else None) or 'unknown'}"
    return hashlib.sha256(source.encode()).hexdigest()


def device_signature(context: SessionContext | None) -> str | None:
    """The machine's signature as stored - a SHA-256 - or None without one."""
    if context is None or not context.device_signature:
        return None
    return hashlib.sha256(f"sig:{context.device_signature}".encode()).hexdigest()


#: (User-Agent marker, browser). Brand names, so not translated.
_BROWSERS = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("Chrome/", "Chrome"),
    ("Firefox/", "Firefox"),
    ("Safari/", "Safari"),
)
#: (User-Agent marker, which `labels.device.*` names it). Android without
#: "Mobile" is a tablet.
_DEVICES = (
    ("iPhone", "iphone"),
    ("iPad", "ipad"),
    ("Android", "android_phone"),
    ("Windows", "windows"),
    ("Mac OS X", "mac"),
    ("CrOS", "chromebook"),
    ("Linux", "linux"),
)
_MOBILE = re.compile(r"Mobi|Android|iPhone|iPad")


def describe(
    user_agent: str | None, language: Language | None = None
) -> tuple[str, DeviceKind]:
    """ "Windows computer (Chrome)" - the device, and the browser it was last
    used with - and whether it's a phone, in `language` or the request's.
    Enough to recognise a device by, not a full User-Agent parser."""
    if not user_agent:
        return Message("labels.device.unknown").render(language), DeviceKind.DESKTOP
    browser = next((name for marker, name in _BROWSERS if marker in user_agent), None)
    device = next((key for marker, key in _DEVICES if marker in user_agent), None)
    if device == "android_phone" and "Mobile" not in user_agent:
        device = "android_tablet"
    device_name = (
        Message(f"labels.device.{device}").render(language) if device else None
    )
    if device_name and browser:
        name = Message(
            "labels.device_name", device=device_name, browser=browser
        ).render(language)
    else:
        name = device_name or browser or user_agent[:60]
    kind = DeviceKind.MOBILE if _MOBILE.search(user_agent) else DeviceKind.DESKTOP
    return name[:DEVICE_NAME_MAX_LENGTH], kind


def _live() -> list:
    return [RefreshToken.revoked_at.is_(None), RefreshToken.expires_at > utc_now()]


class DeviceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.activity = ActivityLogService(session, ActivityModule.AUTH)

    # -- The rules ----------------------------------------------------------

    @staticmethod
    def is_ruled(user: User) -> bool:
        """A customer account - the customer role and no other."""
        roles = user.role_slugs
        return bool(roles) and roles <= {DEVICE_RULED_ROLE}

    async def policy_for(self, user: User) -> DevicePolicy:
        if not self.is_ruled(user):
            return NO_RULES
        limit = settings.customer_device_limit
        return DevicePolicy(
            limit=limit if limit > 0 else None,
            single_session=settings.customer_single_session,
        )

    # -- Signing in ---------------------------------------------------------

    async def admit(
        self, user: User, context: SessionContext | None, *, enforce: bool = True
    ) -> UserDevice:
        """The device a new session goes on - registered if it's new.

        With `enforce` (a sign-in) the account's rules come first: a new
        device past the limit is refused, and so is any device while another
        holds a live session. A session from before devices were tracked
        can't be placed on any device, so it is ended rather than left to
        count as a second one. Nothing is committed here - the caller owns
        the transaction.
        """
        key, signature = device_key(context), device_signature(context)
        same = await self._same_device(user.id, key, signature)
        device = same[0] if same else None
        policy = await self.policy_for(user) if enforce else NO_RULES

        if (
            device is None
            and policy.limit is not None
            and await self._count(user.id) >= policy.limit
        ):
            raise ConflictException(
                Message(DEVICE_LIMIT_KEY, limit=policy.limit),
                error_code=ErrorCode.DEVICE_LIMIT_REACHED,
            )
        if policy.single_session:
            if await self._live_elsewhere(user.id, [row.id for row in same]):
                raise ConflictException(
                    Message(SIGNED_IN_ELSEWHERE_KEY),
                    error_code=ErrorCode.SIGNED_IN_ELSEWHERE,
                )
            await self._end_untracked(user.id)

        now = utc_now()
        user_agent = context.user_agent if context else None
        name, kind = describe(user_agent, DEFAULT_LANGUAGE)
        if device is None:
            device = UserDevice(user_id=user.id, device_key=key)
            self.session.add(device)
        if signature is not None:
            device.signature = signature
        device.name, device.kind = name, kind.value
        device.user_agent = user_agent
        device.ip_address = context.ip_address if context else None
        device.last_login_at = device.last_seen_at = now
        await self.session.flush()
        return device

    async def touch(
        self, device_id: uuid.UUID | None, context: SessionContext | None
    ) -> None:
        """A session on this device was renewed: it's in use."""
        if device_id is None:
            return
        values: dict = {"last_seen_at": utc_now()}
        if context is not None and context.ip_address:
            values["ip_address"] = context.ip_address
        await self.session.execute(
            update(UserDevice).where(UserDevice.id == device_id).values(**values)
        )

    # -- Device management ----------------------------------------------------

    async def list_for(self, user: User, context: SessionContext | None) -> DeviceList:
        """The account's devices, most recently used first: which one this is,
        and which hold a live session."""
        same = await self._same_device(
            user.id, device_key(context), device_signature(context)
        )
        current = same[0].id if same else None
        devices = (
            await self.session.scalars(
                select(UserDevice)
                .where(UserDevice.user_id == user.id)
                .order_by(UserDevice.last_seen_at.desc())
            )
        ).all()
        live = set(
            (
                await self.session.scalars(
                    select(RefreshToken.device_id).where(
                        RefreshToken.user_id == user.id,
                        RefreshToken.device_id.is_not(None),
                        *_live(),
                    )
                )
            ).all()
        )
        policy = await self.policy_for(user)
        return DeviceList(
            device_limit=policy.limit,
            single_session=policy.single_session,
            devices=[
                DeviceRead.model_validate(device).model_copy(
                    update={
                        "signed_in": device.id in live,
                        "is_current": device.id == current,
                    }
                )
                for device in devices
            ],
        )

    async def sign_out(self, user: User, device_id: uuid.UUID) -> int:
        """End the sessions on one device; it stays registered. Returns how
        many were open."""
        device = await self._own(user, device_id)
        ended = await self._revoke_on(device.id, RevocationReason.LOGOUT)
        await self.activity.record(
            ActivityAction.LOGOUT,
            entity=device,
            description=Message("activity.auth.device_signed_out", device=device.name),
            new_values={"sessions_ended": ended},
        )
        await self.session.commit()
        return ended

    async def remove(self, user: User, device_id: uuid.UUID) -> int:
        """Forget a device - freeing its slot - and end its sessions."""
        device = await self._own(user, device_id)
        ended = await self._revoke_on(device.id, RevocationReason.DEVICE_REMOVED)
        name = device.name
        await self.session.delete(device)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=device,
            description=Message("activity.auth.device_removed", device=name),
            old_values={"name": name, "sessions_ended": ended},
        )
        await self.session.commit()
        return ended

    async def clear(self, user: User) -> dict[str, int]:
        """Sign out everywhere and forget every device - this one too."""
        ended = (
            await self.session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
                )
                .values(
                    revoked_at=utc_now(),
                    revoked_reason=RevocationReason.LOGOUT_ALL.value,
                )
            )
        ).rowcount
        removed = (
            await self.session.execute(
                delete(UserDevice).where(UserDevice.user_id == user.id)
            )
        ).rowcount
        await self.activity.record(
            ActivityAction.LOGOUT,
            entity_type="User",
            entity_id=user.id,
            description=Message(
                "activity.auth.devices_cleared", devices=removed, sessions=ended
            ),
            new_values={"sessions_ended": ended, "devices_removed": removed},
        )
        await self.session.commit()
        return {"sessions_ended": ended, "devices_removed": removed}

    # -- Lookups ------------------------------------------------------------

    async def _same_device(
        self, user_id: uuid.UUID, key: str, signature: str | None
    ) -> list[UserDevice]:
        """The account's rows for the machine at hand: the one this browser
        registered first, then any other browser's on the same machine (same
        signature), most recently used first. Empty for a new device."""
        match = UserDevice.device_key == key
        if signature is not None:
            match = or_(match, UserDevice.signature == signature)
        rows = (
            await self.session.scalars(
                select(UserDevice)
                .where(UserDevice.user_id == user_id, match)
                .order_by(UserDevice.last_seen_at.desc())
            )
        ).all()
        # Stable: the signature matches keep their recency order.
        return sorted(rows, key=lambda row: row.device_key != key)

    async def _own(self, user: User, device_id: uuid.UUID) -> UserDevice:
        """One of the caller's devices - anyone else's reads as not found."""
        device = await self.session.get(UserDevice, device_id)
        if device is None or device.user_id != user.id:
            raise NotFoundException("user_device")
        return device

    async def _count(self, user_id: uuid.UUID) -> int:
        """Machines, not rows: rows sharing a signature are one machine."""
        machine = func.coalesce(UserDevice.signature, UserDevice.device_key)
        return int(
            await self.session.scalar(
                select(func.count(func.distinct(machine))).where(
                    UserDevice.user_id == user_id
                )
            )
            or 0
        )

    async def _live_elsewhere(
        self, user_id: uuid.UUID, same_device: list[uuid.UUID]
    ) -> bool:
        """Whether another device - none of `same_device` - holds a live
        session."""
        conditions = [
            RefreshToken.user_id == user_id,
            RefreshToken.device_id.is_not(None),
            *_live(),
        ]
        if same_device:
            conditions.append(RefreshToken.device_id.not_in(same_device))
        return bool(
            await self.session.scalar(
                select(select(RefreshToken.id).where(*conditions).exists())
            )
        )

    async def _end_untracked(self, user_id: uuid.UUID) -> None:
        """End live sessions on no device - from before devices were tracked."""
        await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.device_id.is_(None),
                *_live(),
            )
            .values(
                revoked_at=utc_now(),
                revoked_reason=RevocationReason.SINGLE_SESSION.value,
            )
        )

    async def _revoke_on(self, device_id: uuid.UUID, reason: RevocationReason) -> int:
        result = await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.device_id == device_id, RefreshToken.revoked_at.is_(None)
            )
            .values(revoked_at=utc_now(), revoked_reason=reason.value)
        )
        return result.rowcount
