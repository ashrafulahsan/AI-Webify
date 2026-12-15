"""The demo accounts.

One per role, so no role is left without someone to test with, plus a few
that exercise states the single-role accounts do not: several roles at once,
social-only sign-in, and the pending and suspended lifecycle states.

Addresses use `webify.example.com` - `example.com` is reserved by RFC 2606, so
nothing here can ever be delivered to.
"""

from typing import TypedDict

from app.core.constants import Language
from app.modules.users.constants import AuthProvider, UserStatus


class DemoUser(TypedDict, total=False):
    email: str
    phone: str
    first_name: str
    last_name: str
    roles: list[str]
    status: UserStatus
    language: Language
    verified: bool
    with_password: bool
    social: tuple[AuthProvider, str]


#: One account per role, plus a few that exercise states the single-role
#: accounts do not: several roles at once, social-only sign-in, and the
#: pending and suspended lifecycle states.
DEMO_USERS: list[DemoUser] = [
    {
        "email": "superadmin@webify.example.com",
        "phone": "+8801700000001",
        "first_name": "Avery",
        "last_name": "Stone",
        "roles": ["super-admin"],
        "status": UserStatus.ACTIVE,
        "verified": True,
    },
    {
        "email": "admin@webify.example.com",
        "phone": "+8801700000002",
        "first_name": "Jordan",
        "last_name": "Lee",
        "roles": ["admin"],
        "status": UserStatus.ACTIVE,
        "verified": True,
    },
    {
        "email": "support@webify.example.com",
        "phone": "+8801700000003",
        "first_name": "Riley",
        "last_name": "Hart",
        "roles": ["support"],
        "status": UserStatus.ACTIVE,
        "verified": True,
        "language": Language.BN,
    },
    {
        "email": "editor@webify.example.com",
        "phone": "+8801700000004",
        "first_name": "Morgan",
        "last_name": "Blake",
        "roles": ["content-editor"],
        "status": UserStatus.ACTIVE,
        "verified": True,
        "language": Language.BN,
    },
    {
        "email": "customer@webify.example.com",
        "phone": "+8801700000005",
        "first_name": "Casey",
        "last_name": "Reed",
        "roles": ["customer"],
        "status": UserStatus.ACTIVE,
        "verified": True,
    },
    # Two roles at once - the case a single `role_id` column could not model.
    {
        "email": "support.editor@webify.example.com",
        "phone": "+8801700000006",
        "first_name": "Taylor",
        "last_name": "Quinn",
        "roles": ["support", "content-editor"],
        "status": UserStatus.ACTIVE,
        "verified": True,
    },
    # Signed up through Google, so no password and no phone.
    {
        "email": "google.user@webify.example.com",
        "first_name": "Drew",
        "last_name": "Parker",
        "roles": ["customer"],
        "status": UserStatus.ACTIVE,
        "verified": True,
        "with_password": False,
        "social": (AuthProvider.GOOGLE, "google-demo-1001"),
    },
    # Registered but not yet verified.
    {
        "email": "pending@webify.example.com",
        "phone": "+8801700000008",
        "first_name": "Sam",
        "last_name": "Ellis",
        "roles": ["customer"],
        "status": UserStatus.PENDING,
        "verified": False,
    },
    # Blocked by an administrator.
    {
        "email": "suspended@webify.example.com",
        "phone": "+8801700000009",
        "first_name": "Alex",
        "last_name": "Morgan",
        "roles": ["customer"],
        "status": UserStatus.SUSPENDED,
        "verified": True,
    },
]
