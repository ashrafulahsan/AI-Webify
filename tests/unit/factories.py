"""In-memory model instances for unit tests.

Built with SQLAlchemy's constructors and never added to a session, so they
cost nothing and need no database - but their derived properties
(`User.highest_level`, `User.permission_scopes`, `Role.permission_scopes`)
work exactly as on loaded rows.

    admin = make_user(make_role("admin", level=90, grants=["user.view"]))
"""

import uuid
from collections.abc import Iterable, Mapping

import app.main  # noqa: F401  - registers every model, so relationships resolve
from app.modules.media.constants import MediaType
from app.modules.media.models.media_file import MediaFile
from app.modules.permissions.constants import DataScope, split_code
from app.modules.permissions.models.permission import Permission
from app.modules.permissions.models.role_permission import RolePermission
from app.modules.roles.models.role import Role
from app.modules.users.constants import UserStatus
from app.modules.users.models.user import User

Grants = Mapping[str, DataScope | str] | Iterable[str]


def make_permission(code: str) -> Permission:
    resource, action = split_code(code)
    return Permission(
        id=uuid.uuid4(),
        code=code,
        resource=resource,
        action=action,
        name=code,
        is_system=True,
    )


def make_role(
    slug: str = "custom",
    *,
    level: int = 50,
    grants: Grants = (),
    is_system: bool = False,
    name: str | None = None,
) -> Role:
    """A role holding `grants`: codes (granted at `all`) or `{code: scope}`."""
    scoped = (
        {code: DataScope(scope) for code, scope in grants.items()}
        if isinstance(grants, Mapping)
        else dict.fromkeys(grants, DataScope.ALL)
    )
    role = Role(
        id=uuid.uuid4(),
        name=name or slug.replace("-", " ").title(),
        slug=slug,
        level=level,
        is_system=is_system,
    )
    permissions = {code: make_permission(code) for code in scoped}
    role.permissions = list(permissions.values())
    role.grants = [
        RolePermission(
            id=uuid.uuid4(),
            role_id=role.id,
            permission_id=permissions[code].id,
            scope=scope.value,
            permission=permissions[code],
        )
        for code, scope in scoped.items()
    ]
    return role


def make_user(
    *roles: Role,
    email: str | None = None,
    status: UserStatus = UserStatus.ACTIVE,
) -> User:
    """An account holding `roles`; with none, it outranks nothing (level 0)."""
    user = User(
        id=uuid.uuid4(),
        email=email or f"user.{uuid.uuid4().hex[:8]}@tests.webify.example.com",
        first_name="Test",
        status=status,
    )
    user.roles = list(roles)
    return user


def make_media(**values) -> MediaFile:
    """A library file: a PNG unless `media_type` and the rest say otherwise."""
    media_id = values.pop("id", uuid.uuid4())
    return MediaFile(
        id=media_id,
        title=values.pop("title", "Logo"),
        file_name=values.pop("file_name", "logo.png"),
        storage_key=values.pop("storage_key", f"library/2026/12/{media_id.hex}.png"),
        url=values.pop("url", f"/media/library/2026/12/{media_id.hex}.png"),
        media_type=values.pop("media_type", MediaType.IMAGE.value),
        mime_type=values.pop("mime_type", "image/png"),
        extension=values.pop("extension", ".png"),
        size_bytes=values.pop("size_bytes", 100),
        **values,
    )
