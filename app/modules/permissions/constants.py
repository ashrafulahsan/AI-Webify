"""Constants for the permissions module.

Permission codes are `resource.action`: `user.view`, `role.create`. The
resource and action are stored as separate columns too, so an admin screen can
render the familiar grid of resources down the side and actions across the top.
"""

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.constants import Language

PERMISSION_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")

PERMISSION_CODE_MAX_LENGTH = 100
PERMISSION_NAME_MAX_LENGTH = 150
PERMISSION_PART_MAX_LENGTH = 50

CODE_SEPARATOR = "."

DATA_SCOPE_MAX_LENGTH = 20


class DataScope(StrEnum):
    """Which records a granted permission reaches.

    A permission says what a role may *do* - `user.view`. The scope on the
    grant says *to which rows*: the same `user.view` can mean every account
    for an admin and only their own for a narrower role.

    Display names live under `labels.data_scope.<value>`.
    """

    #: Records the caller owns: they bought it, raised it, created it.
    OWN = "own"
    #: Records linked to the caller by an assignment (and their own).
    ASSIGNED = "assigned"
    #: Every record.
    ALL = "all"


#: Breadth ordering. A user holding the same permission through two roles
#: gets the wider of the two, exactly as holding it at all is a union.
DATA_SCOPE_RANK: dict[DataScope, int] = {
    DataScope.OWN: 1,
    DataScope.ASSIGNED: 2,
    DataScope.ALL: 3,
}


def widest_scope(scopes: Iterable[DataScope | str]) -> DataScope | None:
    """The broadest of `scopes`, or `None` when there are none."""
    return max(
        (DataScope(scope) for scope in scopes),
        key=DATA_SCOPE_RANK.__getitem__,
        default=None,
    )


class PermissionAction(StrEnum):
    """Verbs a permission can grant.

    Display names live in the `translations` table under
    `labels.permission_action.<value>`.
    """

    VIEW = "view"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    ASSIGN = "assign"
    IMPORT = "import"
    EXPORT = "export"
    #: Take content live, pull it back, or retire it.
    PUBLISH = "publish"
    # -- The support desk's own verbs, as in bwin -----------------------
    #: See every ticket, whoever raised or works it.
    VIEW_ALL = "view_all"
    REPLY = "reply"
    #: Move a ticket through its lifecycle.
    STATUS = "status"
    PRIORITY = "priority"
    #: File a ticket under another category.
    CATEGORY = "category"
    ESCALATE = "escalate"
    #: Read and write the notes staff keep from the requester.
    INTERNAL_NOTE = "internal_note"
    MERGE = "merge"
    #: Read the statistics.
    REPORT = "report"


class PermissionResource(StrEnum):
    """Things a permission can apply to.

    Display names live under `labels.permission_resource.<value>`.
    """

    USER = "user"
    ROLE = "role"
    PERMISSION = "permission"
    TRANSLATION = "translation"
    ACTIVITY_LOG = "activity_log"
    CATEGORY = "category"
    MEDIA = "media"
    GALLERY = "gallery"
    MENU = "menu"
    #: A list's items; the lists themselves are categories.
    LIST = "list"
    #: A list's form: the fields its items answer.
    LIST_FIELD = "list_field"
    POST = "post"
    #: Moderating readers' comments on posts; writing one needs only an
    #: account.
    POST_COMMENT = "post_comment"
    #: Site settings: the website's name, contact details, header and footer.
    SETTING = "setting"
    #: What visitors send through the website's contact forms.
    INQUIRY = "inquiry"
    #: Announcements to accounts; reading one's own needs only an account.
    NOTIFICATION = "notification"
    #: The newsletter's list of addresses; signing up needs no account.
    SUBSCRIPTION = "subscription"
    #: Support tickets: raising, answering and working them.
    TICKET = "ticket"
    #: The website's popup, header and footer bars; reading the active
    #: ones needs no account.
    ANNOUNCEMENT = "announcement"


#: Which actions exist for each resource: exactly the codes the routes are
#: guarded by. `tests/unit/test_route_access.py` holds the two together, and
#: at startup a code no route uses any more is removed from the database.
#: So adding an endpoint with a new code means listing it here, and removing
#: the last endpoint with a code means removing it here.
SYSTEM_PERMISSIONS: dict[str, list[str]] = {
    PermissionResource.USER: ["view", "create", "update", "delete"],
    PermissionResource.ROLE: ["view", "create", "update", "delete", "assign"],
    PermissionResource.PERMISSION: ["view", "create", "update", "delete", "assign"],
    PermissionResource.TRANSLATION: ["view", "create", "update", "delete", "import"],
    # No create, update or delete: the platform writes these entries and
    # nothing may edit or remove one, so the codes that would allow it are
    # never defined. A permission that does not exist cannot be granted by
    # mistake.
    PermissionResource.ACTIVITY_LOG: ["view"],
    # Category types and the categories inside them share these codes.
    PermissionResource.CATEGORY: ["view", "create", "update", "delete"],
    PermissionResource.MEDIA: ["view", "create", "update", "delete"],
    PermissionResource.GALLERY: ["view", "create", "update", "delete"],
    PermissionResource.MENU: ["view", "create", "update", "delete"],
    PermissionResource.LIST: ["view", "create", "update", "delete"],
    PermissionResource.LIST_FIELD: ["view", "create", "update", "delete"],
    # `publish` takes a post live, back to draft or into the archive: who
    # writes need not be who decides what goes live.
    PermissionResource.POST: ["view", "create", "update", "delete", "publish"],
    # No create: any signed-in account comments, through `/my-post-comments`.
    PermissionResource.POST_COMMENT: ["view", "update", "delete"],
    # `create` and `delete` add and remove keys; `update` changes values,
    # visibility and order.
    PermissionResource.SETTING: ["view", "create", "update", "delete"],
    # No create: only the public contact form makes an inquiry.
    PermissionResource.INQUIRY: ["view", "update", "delete"],
    # `create` sends one; bwin's `send`, which no route used, was left out.
    # Reading one's own goes through `/my-notifications`, on any account.
    PermissionResource.NOTIFICATION: ["view", "create", "update", "delete"],
    # `create` adds an address already confirmed; `update` also confirms,
    # unsubscribes or retires one by hand. Signing up, confirming and
    # unsubscribing through `/newsletter` need no account.
    PermissionResource.SUBSCRIPTION: ["view", "create", "update", "delete"],
    # bwin's fourteen. `view` reaches as far as its grant's scope (own,
    # assigned, all); `view_all` and `assign` open the whole queue. Each
    # workflow move has its own code, so a role gets the part of the desk it
    # works.
    PermissionResource.TICKET: [
        "view",
        "view_all",
        "create",
        "reply",
        "assign",
        "status",
        "priority",
        "category",
        "escalate",
        "internal_note",
        "merge",
        "export",
        "report",
        "delete",
    ],
    # `update` also switches one on and off and changes its image. The
    # website reads the active ones through `/public/announcements`.
    PermissionResource.ANNOUNCEMENT: ["view", "create", "update", "delete"],
}


def build_code(resource: str, action: str) -> str:
    return f"{resource}{CODE_SEPARATOR}{action}"


def split_code(code: str) -> tuple[str, str]:
    """`user.view` -> `("user", "view")`."""
    resource, _, action = code.partition(CODE_SEPARATOR)
    return resource, action


# -- Display labels -------------------------------------------------------
#
# Nothing here is English. A permission's name is built from three
# translations: the resource (`labels.permission_resource.user` - "users"),
# the action (`labels.permission_action.view` - "View") and the template that
# joins them (`labels.permission_name` - "{action} {resource}"), which is what
# lets a language put the verb last. A code can override the whole name with
# `labels.permission.<resource>.<action>.name`.


def resource_label_key(resource: str) -> str:
    """The resource as a noun inside a sentence: "users"."""
    return f"labels.permission_resource.{resource}"


def resource_group_key(resource: str) -> str:
    """The resource as a heading on the permission grid: "Users"."""
    return f"labels.permission_group.{resource}"


def action_label_key(action: str) -> str:
    return f"labels.permission_action.{action}"


def permission_label_key(code: str, field: str = "name") -> str:
    """Key holding one permission's own `name` or `description`."""
    return f"labels.permission.{code}.{field}"


PERMISSION_NAME_TEMPLATE_KEY = "labels.permission_name"


def build_label(resource: str, action: str, language: "Language | None" = None) -> str:
    """`("user", "view")` -> "View users", in `language` or the request's.

    Falls back to the raw resource and action where a label is missing, so
    a permission added by hand still gets a readable name.
    """
    from app.core.i18n import Message, lookup_or

    override = lookup_or(
        permission_label_key(build_code(resource, action)), None, language
    )
    if override is not None:
        return override

    return Message(
        PERMISSION_NAME_TEMPLATE_KEY,
        action=lookup_or(action_label_key(action), action.replace("_", " "), language),
        resource=lookup_or(
            resource_label_key(resource), resource.replace("_", " "), language
        ),
    ).render(language)


def display_name(code: str, stored: str) -> str:
    """A permission's name for the reader, in the request language.

    Its own label if it has one; else built from the resource and action
    labels, when both exist; else the name stored on the row.
    """
    from app.core.catalog import catalog
    from app.core.i18n import get_current_language

    language = get_current_language()
    override = catalog.lookup(permission_label_key(code), language)
    if override is not None:
        return override

    resource, action = split_code(code)
    if (
        catalog.lookup(resource_label_key(resource), language) is None
        or catalog.lookup(action_label_key(action), language) is None
    ):
        return stored
    return build_label(resource, action, language)


def display_description(code: str, stored: str | None) -> str | None:
    """A permission's description for the reader, or the stored one."""
    from app.core.i18n import lookup_or

    return lookup_or(permission_label_key(code, "description"), stored)


def all_permission_codes() -> list[str]:
    """Every seeded permission code, in a stable order."""
    return [
        build_code(resource, action)
        for resource, actions in SYSTEM_PERMISSIONS.items()
        for action in actions
    ]


#: Sentinel meaning "every permission", used by Super Admin.
ALL_PERMISSIONS = "*"


def _codes_for(resource: str, *actions: str) -> list[str]:
    return [build_code(resource, action) for action in actions]


#: Self-service: every role holds these at `own`, because anyone with an
#: account may use them. The endpoints behind them always act on the caller's
#: own records. None yet - a customer's own account is reached through
#: `own_account()` routes (`/auth/me`, `/my-activity-logs`), not a permission.
SELF_SERVICE_PERMISSIONS: list[str] = []

#: Permissions whose routes only ever act on the caller's own records. Their
#: routes ignore the grant's scope, so `own` is the only one that says what
#: the grant does.
OWN_ONLY_PERMISSIONS: list[str] = [*SELF_SERVICE_PERMISSIONS]

#: The scopes a permission may be granted at, where they differ from its
#: resource's (see `app.shared.access.registry.resource_scopes`), narrowest
#: first.
PERMISSION_SCOPES: dict[str, tuple[DataScope, ...]] = {
    **dict.fromkeys(OWN_ONLY_PERMISSIONS, (DataScope.OWN,)),
    # Both open the whole ticket queue (`app.modules.support.policy`), as in
    # bwin. Narrowed, they would still filter the rows and hide tickets the
    # desk expects to see.
    "ticket.view_all": (DataScope.ALL,),
    "ticket.assign": (DataScope.ALL,),
}

#: Every code of the support desk, which administrators hold in full.
_ALL_TICKET_CODES = [
    f"{PermissionResource.TICKET}{CODE_SEPARATOR}{action}"
    for action in SYSTEM_PERMISSIONS[PermissionResource.TICKET]
]

#: Default grants applied when the platform is seeded. Administrators can
#: change any of this afterwards; it is a starting point, not a constraint.
#: The scope of each grant is in `DEFAULT_GRANT_SCOPES`; unlisted means `all`.
DEFAULT_ROLE_PERMISSIONS: dict[str, list[str] | str] = {
    "super-admin": ALL_PERMISSIONS,
    "admin": [
        *_codes_for("user", "view", "create", "update", "delete"),
        *_codes_for("role", "view", "create", "update", "delete", "assign"),
        # Grants permissions to roles, but does not define new codes: those
        # name routes that exist in code, which is the platform's business.
        *_codes_for("permission", "view", "assign"),
        *_codes_for("translation", "view", "create", "update", "delete", "import"),
        *_codes_for("activity_log", "view"),
        *_codes_for("category", "view", "create", "update", "delete"),
        *_codes_for("media", "view", "create", "update", "delete"),
        *_codes_for("gallery", "view", "create", "update", "delete"),
        *_codes_for("menu", "view", "create", "update", "delete"),
        *_codes_for("list", "view", "create", "update", "delete"),
        *_codes_for("list_field", "view", "create", "update", "delete"),
        *_codes_for("post", "view", "create", "update", "delete", "publish"),
        *_codes_for("post_comment", "view", "update", "delete"),
        *_codes_for("setting", "view", "create", "update", "delete"),
        *_codes_for("inquiry", "view", "update", "delete"),
        *_codes_for("notification", "view", "create", "update", "delete"),
        *_codes_for("subscription", "view", "create", "update", "delete"),
        *_ALL_TICKET_CODES,
        *_codes_for("announcement", "view", "create", "update", "delete"),
        *SELF_SERVICE_PERMISSIONS,
    ],
    # Helps customers: looks accounts up and reads what happened to them,
    # changing nothing there. Works the contact inbox, as in bwin: reads
    # inquiries and moves them along, but deleting is an admin's call. Sees
    # what was announced, so it can answer about it, but sends nothing. Looks
    # an address up on the newsletter's list when somebody asks about it.
    # Works the whole support desk, as in bwin, except deleting tickets,
    # which is an admin's call. Sees the website's announcements, as it
    # sees the notifications, to answer about them.
    "support": [
        *_codes_for("user", "view"),
        *_codes_for("activity_log", "view"),
        *_codes_for("translation", "view"),
        *_codes_for("inquiry", "view", "update"),
        *_codes_for("notification", "view"),
        *_codes_for("subscription", "view"),
        *[code for code in _ALL_TICKET_CODES if code != "ticket.delete"],
        *_codes_for("announcement", "view"),
        *SELF_SERVICE_PERMISSIONS,
    ],
    # Looks after the platform's wording: edits existing text, but adding
    # and removing keys follows the code, which is for administrators. Files
    # content under categories, builds galleries, arranges the menus and
    # fills lists in too, but deleting one is an admin's call, and so is
    # designing a list's form. Writes posts and moderates their comments, but
    # publishing and deleting are an admin's call. Uploads freely, and tidies
    # away their own uploads - `media.delete` at `own`, see
    # DEFAULT_GRANT_SCOPES. Site settings are an admin's, as in bwin. Reads
    # the contact inbox, as bwin's content manager does, but leaves working
    # it to support. Runs the newsletter's list and the website's
    # announcements in full, deleting included, as bwin's content manager
    # does.
    "content-editor": [
        *_codes_for("translation", "view", "update"),
        *_codes_for("category", "view", "create", "update"),
        *_codes_for("media", "view", "create", "update", "delete"),
        *_codes_for("gallery", "view", "create", "update"),
        *_codes_for("menu", "view", "create", "update"),
        *_codes_for("list", "view", "create", "update"),
        *_codes_for("list_field", "view"),
        *_codes_for("post", "view", "create", "update"),
        *_codes_for("post_comment", "view", "update"),
        *_codes_for("inquiry", "view"),
        *_codes_for("subscription", "view", "create", "update", "delete"),
        *_codes_for("announcement", "view", "create", "update", "delete"),
        *SELF_SERVICE_PERMISSIONS,
    ],
    # Customers manage their own account through `/auth/me` and the other
    # own-account routes; no staff screen is theirs. They raise tickets, read
    # them and reply, at `own` (NARROWED_DEFAULT_GRANTS), as bwin's students.
    "customer": [
        *_codes_for("ticket", "view", "create", "reply"),
        *SELF_SERVICE_PERMISSIONS,
    ],
}


def _scoped(scope: DataScope, *codes: str) -> dict[str, DataScope]:
    return dict.fromkeys(codes, scope)


#: Default grants narrower than `all`, beyond the self-service ones.
NARROWED_DEFAULT_GRANTS: dict[str, dict[str, DataScope]] = {
    # Deletes the files they uploaded, not the ones others did.
    "content-editor": _scoped(DataScope.OWN, "media.delete"),
    # Their own tickets: the ones raised by them or for them.
    "customer": _scoped(
        DataScope.OWN, *_codes_for("ticket", "view", "create", "reply")
    ),
}

#: The scope of each default grant, where it is narrower than `all`.
DEFAULT_GRANT_SCOPES: dict[str, dict[str, DataScope]] = {
    slug: _scoped(DataScope.OWN, *SELF_SERVICE_PERMISSIONS)
    | NARROWED_DEFAULT_GRANTS.get(slug, {})
    for slug in DEFAULT_ROLE_PERMISSIONS
    if slug != "super-admin"
}
