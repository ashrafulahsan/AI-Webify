"""The role-permission mapping table.

Carries a surrogate `id` primary key, matching every other table in the
schema, so a single grant can be addressed on its own and the row can later
gain attributes such as `granted_by` without a key change.

The `UNIQUE (role_id, permission_id)` constraint is what actually prevents
duplicate grants. It is doing the job the composite primary key used to do,
and removing it would let the same permission be granted twice.

Each grant also carries a `scope` - `own`, `assigned` or `all` - saying which
records the permission reaches for that role. See `DataScope`.

The table is written through the repository as plain Core statements, and read
two ways: as `secondary` behind `Role.permissions`, and through the read-only
`RolePermission` mapping below, which is how a role exposes each grant's scope.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Table,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, relationship

from app.core.database import Base
from app.modules.permissions.constants import DATA_SCOPE_MAX_LENGTH, DataScope
from app.modules.permissions.models.permission import Permission

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column(
        "id",
        PgUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "role_id",
        PgUUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "permission_id",
        PgUUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "granted_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    ),
    Column(
        "scope",
        String(DATA_SCOPE_MAX_LENGTH),
        # `all` is what every grant meant before scopes existed, so rows
        # written without one keep exactly the reach they always had.
        server_default=DataScope.ALL.value,
        nullable=False,
    ),
    UniqueConstraint(
        "role_id", "permission_id", name="uq_role_permissions_role_permission"
    ),
    CheckConstraint(
        "scope IN ({})".format(", ".join(f"'{scope.value}'" for scope in DataScope)),
        name="scope_known",
    ),
    # The unique index above already serves lookups leading with `role_id`.
    # This one covers the reverse direction - "which roles hold this
    # permission" - which would otherwise scan the whole table.
    Index("ix_role_permissions_permission_id", "permission_id"),
)


class RolePermission(Base):
    """One grant: a permission, held by a role, at a scope.

    Mapped onto the existing table rather than replacing it, so the writes in
    the repository and `Role.permissions` stay exactly as they were. Only read
    through `Role.grants`, which is view-only - nothing persists through this
    class.
    """

    __table__ = role_permissions

    id: Mapped[uuid.UUID]
    role_id: Mapped[uuid.UUID]
    permission_id: Mapped[uuid.UUID]
    granted_at: Mapped[datetime]
    scope: Mapped[str]

    permission: Mapped[Permission] = relationship(
        # Joined, so loading a role's grants is one query rather than two.
        lazy="joined",
        viewonly=True,
    )

    @property
    def code(self) -> str:
        return self.permission.code

    @property
    def data_scope(self) -> DataScope:
        return DataScope(self.scope)

    def __repr__(self) -> str:
        return f"<RolePermission {self.permission_id} scope={self.scope}>"
