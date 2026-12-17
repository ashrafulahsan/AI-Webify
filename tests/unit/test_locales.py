"""Every string the code can send has a translation, in every language.

The locale files are what fills the `translations` table, so a key missing
here reaches a user as the raw key. These tests read the code itself - every
`Message("...")` literal, every custom validation error, every enum whose
values are shown through `labels.*` - so a new message without a translation
fails here rather than in front of a reader.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.core.config import BASE_DIR
from app.core.constants import Language
from app.core.exceptions import _ERROR_CODE_TO_KEY, AppException
from app.core.locales import load_all_locales
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
    ActivityStatus,
)
from app.modules.announcements.constants import (
    AnnouncementContentType,
    AnnouncementPlacement,
)
from app.modules.auth.constants import DeviceKind, RevocationReason, SignInPortal
from app.modules.categories.constants import CategoryStatus
from app.modules.galleries.constants import GalleryStatus
from app.modules.inquiries.constants import InquiryStatus, InterestedIn
from app.modules.lists.constants import ListStatus
from app.modules.media.constants import MediaType, MediaUsageKind
from app.modules.menus.constants import MenuStatus
from app.modules.notifications.constants import (
    DeliveryType,
    NotificationPriority,
    NotificationType,
    SystemEvent,
    event_text_key,
)
from app.modules.permissions.constants import (
    SYSTEM_PERMISSIONS,
    DataScope,
    PermissionAction,
    PermissionResource,
    all_permission_codes,
)
from app.modules.posts.constants import CommentStatus, PostStatus, ReactionType
from app.modules.roles.constants import SYSTEM_ROLES, role_label_key
from app.modules.settings.constants import SettingGroup, SettingType
from app.modules.subscriptions.constants import SubscriptionStatus
from app.modules.support.constants import (
    TicketActivityType,
    TicketPriority,
    TicketSource,
    TicketStatus,
)
from app.modules.translations.constants import TRANSLATION_KEY_PATTERN
from app.modules.users.constants import AuthProvider, UserStatus
from app.shared.custom_fields.constants import FieldType, field_type_label_key

LOCALES = load_all_locales()
ENGLISH = LOCALES[Language.EN]
SOURCE_DIRS = (BASE_DIR / "app", BASE_DIR / "scripts")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def _python_files() -> Iterator[Path]:
    for directory in SOURCE_DIRS:
        yield from directory.rglob("*.py")


def _message_calls() -> dict[str, set[str]]:
    """Literal keys passed to `Message(...)`, with the parameters each gets."""
    calls: dict[str, set[str]] = {}

    for path in _python_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name != "Message":
                continue

            first = node.args[0]
            candidates = (
                [first]
                if isinstance(first, ast.Constant)
                else [first.body, first.orelse] if isinstance(first, ast.IfExp) else []
            )
            params = {keyword.arg for keyword in node.keywords if keyword.arg}
            for candidate in candidates:
                if isinstance(candidate, ast.Constant) and isinstance(
                    candidate.value, str
                ):
                    calls.setdefault(candidate.value, set()).update(params)

    return calls


def _custom_validation_types() -> set[str]:
    """First argument of every `PydanticCustomError(...)` in the code."""
    types: set[str] = set()

    for path in _python_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "PydanticCustomError"
                and isinstance(node.args[0], ast.Constant)
            ):
                types.add(node.args[0].value)

    return types


def _dynamic_keys() -> list[str]:
    """Keys the code builds from enum values and seeded definitions."""
    return [
        *(f"labels.permission_action.{a}" for a in PermissionAction),
        *(f"labels.permission_resource.{r}" for r in PermissionResource),
        *(f"labels.permission_group.{r}" for r in PermissionResource),
        *(
            f"labels.permission.{resource}.{action}.description"
            for resource, actions in SYSTEM_PERMISSIONS.items()
            for action in actions
        ),
        *(
            role_label_key(role["slug"], field)
            for role in SYSTEM_ROLES
            for field in ("name", "description")
        ),
        *(f"labels.data_scope.{s}" for s in DataScope),
        *(f"labels.user_status.{s}" for s in UserStatus),
        *(f"labels.auth_provider.{p}" for p in AuthProvider),
        *(f"labels.activity_action.{a}" for a in ActivityAction),
        *(f"labels.activity_module.{m}" for m in ActivityModule),
        *(f"labels.activity_status.{s}" for s in ActivityStatus),
        *(f"labels.device_kind.{k}" for k in DeviceKind),
        *(f"labels.revocation_reason.{r}" for r in RevocationReason),
        *(f"labels.sign_in_portal.{p.value}" for p in SignInPortal),
        "labels.identifier_type.email",
        "labels.identifier_type.phone",
        *(f"labels.category_status.{s}" for s in CategoryStatus),
        *(field_type_label_key(t) for t in FieldType),
        *(f"labels.media_type.{t}" for t in MediaType),
        *(f"labels.media_usage.{k}" for k in MediaUsageKind),
        *(f"labels.gallery_status.{s}" for s in GalleryStatus),
        *(f"labels.menu_status.{s}" for s in MenuStatus),
        *(f"labels.list_status.{s}" for s in ListStatus),
        *(f"labels.post_status.{s}" for s in PostStatus),
        *(f"labels.comment_status.{s}" for s in CommentStatus),
        *(f"labels.reaction_type.{r}" for r in ReactionType),
        *(f"labels.setting_type.{t}" for t in SettingType),
        *(f"labels.setting_group.{g}" for g in SettingGroup),
        *(f"labels.inquiry_status.{s}" for s in InquiryStatus),
        *(f"labels.inquiry_interest.{i}" for i in InterestedIn),
        *(f"labels.notification_type.{t}" for t in NotificationType),
        *(f"labels.notification_delivery.{d}" for d in DeliveryType),
        *(f"labels.notification_priority.{p}" for p in NotificationPriority),
        *(f"labels.subscription_status.{s}" for s in SubscriptionStatus),
        *(f"labels.ticket_status.{s}" for s in TicketStatus),
        *(f"labels.ticket_priority.{p}" for p in TicketPriority),
        *(f"labels.ticket_source.{s}" for s in TicketSource),
        *(f"labels.ticket_activity_type.{t}" for t in TicketActivityType),
        *(f"labels.announcement_placement.{p}" for p in AnnouncementPlacement),
        *(f"labels.announcement_content_type.{t}" for t in AnnouncementContentType),
        # The standard wording of what `NotificationManager.send_event` raises.
        *(
            event_text_key(event, field)
            for event in SystemEvent
            for field in ("title", "short_message")
        ),
        # Raised by `get_or_raise` as `NotFoundException("<model>")`.
        "resources.category",
        "resources.category_type",
        "resources.media_file",
        "resources.gallery",
        "resources.menu",
        "resources.list_item",
        "resources.list_field",
        "resources.post",
        "resources.post_comment",
        "resources.post_reaction",
        "resources.setting",
        "resources.contact_inquiry",
        "resources.notification",
        # A recipient's own row, not found as `notification`, never named,
        # but `get_or_raise` could.
        "resources.notification_recipient",
        "resources.subscription",
        # The support desk's records; only a ticket and an attachment are
        # looked up by id, but `get_or_raise` could name any of them.
        "resources.support_ticket",
        "resources.support_ticket_attachment",
        "resources.support_ticket_message",
        "resources.support_ticket_activity",
        "resources.support_ticket_assignment",
        "resources.support_ticket_feedback",
        "resources.support_ticket_status_history",
        # An announcement and the row naming one of its roles; only the
        # announcement is looked up by id.
        "resources.announcement",
        "resources.announcement_role",
        # The website's navigation, raised by `public_tree`.
        "resources.menu_category",
        # The website's list, raised by `ListService.public_tree`.
        "resources.list",
        *_ERROR_CODE_TO_KEY.values(),
        *(cls.message_key for cls in _app_exceptions()),
    ]


def _app_exceptions() -> Iterator[type[AppException]]:
    pending = [AppException]
    while pending:
        cls = pending.pop()
        yield cls
        pending.extend(cls.__subclasses__())


def test_every_language_has_the_same_keys() -> None:
    for language, translations in LOCALES.items():
        assert set(translations) == set(
            ENGLISH
        ), f"{language}: {sorted(set(translations) ^ set(ENGLISH))}"


@pytest.mark.parametrize("language", [lang for lang in Language if lang != "en"])
def test_translations_keep_every_placeholder(language: Language) -> None:
    differing = {
        key: (_placeholders(text), _placeholders(LOCALES[language][key]))
        for key, text in ENGLISH.items()
        if _placeholders(text) != _placeholders(LOCALES[language][key])
    }

    assert differing == {}


def test_every_key_is_a_valid_translation_key() -> None:
    assert [key for key in ENGLISH if not TRANSLATION_KEY_PATTERN.match(key)] == []


def test_every_message_in_the_code_is_translated() -> None:
    missing = sorted(set(_message_calls()) - set(ENGLISH))

    assert missing == []


def test_every_placeholder_is_given_a_value() -> None:
    """A placeholder the code never fills shows through as `{name}`."""
    unfilled = {
        key: sorted(_placeholders(ENGLISH[key]) - params)
        for key, params in _message_calls().items()
        if key in ENGLISH and _placeholders(ENGLISH[key]) - params
    }

    assert unfilled == {}


def test_every_custom_validation_error_is_translated() -> None:
    missing = sorted(
        f"validation.{error}"
        for error in _custom_validation_types()
        if f"validation.{error}" not in ENGLISH
    )

    assert missing == []


def test_every_label_the_code_builds_is_translated() -> None:
    assert sorted(set(_dynamic_keys()) - set(ENGLISH)) == []


@pytest.mark.parametrize("language", list(Language))
def test_permission_labels_name_only_system_permissions(language: Language) -> None:
    """A removed endpoint's permission leaves no labels behind.

    Startup removes the permission and its rows in the translations table,
    but a key still in the locale files would be copied back on every start.
    """
    prefix = "labels.permission."
    codes = set(all_permission_codes())
    labelled = {
        key.removeprefix(prefix).rpartition(".")[0]
        for key in LOCALES[language]
        if key.startswith(prefix)
    }

    assert sorted(labelled - codes) == []
