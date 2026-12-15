"""Roles, permissions, their default grants and translations.

The one seeder that is not demo data. Every environment wants this, including
production, and most of it is applied by migration and at startup as well - so
a run here usually reports zeroes and exists to fill gaps.

Translations are only *added*: a key the table already has keeps its value,
so running this never undoes an edit made through the API. To overwrite the
table from the locale files, use `POST /translations/import`.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.permissions.services.permission import PermissionService
from app.modules.roles.services.role import RoleService
from app.modules.translations.services.translation import TranslationService
from scripts.seed.base import Seeder, SeedOptions


async def seed_reference_data(session: AsyncSession) -> dict[str, int]:
    """Roles, permissions, default grants and translations."""
    translations = await TranslationService(session).sync_missing()

    roles = await RoleService(session).seed_system_roles()

    permissions = PermissionService(session)
    created_permissions = await permissions.seed_system_permissions()
    grants = await permissions.seed_default_role_permissions()

    return {
        "roles": roles,
        "permissions": created_permissions,
        "roles_granted": len(grants),
        "translations": sum(translations.values()),
    }


class ReferenceSeeder(Seeder):
    name = "reference"
    description = "Roles, permissions, default grants and translations."

    async def run(self, session: AsyncSession, options: SeedOptions) -> dict[str, int]:
        counts = await seed_reference_data(session)

        # Relabelled for printing. `seed_reference_data` keeps identifier-ish
        # keys because tests and other callers index into it.
        return {
            "roles": counts["roles"],
            "permissions": counts["permissions"],
            "roles granted": counts["roles_granted"],
            "translations added": counts["translations"],
        }
