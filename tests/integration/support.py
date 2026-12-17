"""Constants and helpers for integration tests.

Imported by tests directly (`from tests.integration.support import ...`);
the fixtures that use them live in `conftest.py`.
"""

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from scripts.seed.users import DEFAULT_PASSWORD

#: pytest's exit status when PostgreSQL cannot be reached, so tooling (the
#: Claude Code test gate) can tell "the database is down" from "a test failed".
DATABASE_UNAVAILABLE_EXIT = 10

API = "/api/v1"
PASSWORD = DEFAULT_PASSWORD

#: The seeded demo accounts, by what the tests use them for.
SUPER_ADMIN = "superadmin@webify.example.com"
ADMIN = "admin@webify.example.com"
SUPPORT = "support@webify.example.com"
EDITOR = "editor@webify.example.com"
CUSTOMER = "customer@webify.example.com"
SUSPENDED = "suspended@webify.example.com"

TEST_EMAIL_DOMAIN = "tests.webify.example.com"


def unique_email(prefix: str = "user") -> str:
    """An address no other test, or earlier run, has used."""
    return f"{prefix}.{uuid.uuid4().hex[:10]}@{TEST_EMAIL_DOMAIN}"


def sign_in(client: TestClient, identifier: str, password: str = PASSWORD) -> str:
    """An access token for `identifier`, or a failed assertion saying why."""
    response = client.post(
        f"{API}/auth/login", json={"identifier": identifier, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["tokens"]["access_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# -- Test data in the media library and galleries -------------------------

#: Every file a test uploads is named with this prefix, so its library row can
#: be found and removed. The bytes go to the run's temporary `UPLOAD_DIR`,
#: which `tests/conftest.py` deletes when the run ends.
QA_FILE_PREFIX = "qa-"


def qa_file(name: str) -> str:
    """`logo.png` -> `qa-1a2b3c4d-logo.png`: a test upload's file name."""
    return f"{QA_FILE_PREFIX}{uuid.uuid4().hex[:8]}-{name}"


async def remove_test_categories(session: AsyncSession) -> None:
    """Delete the types and categories tests made, and their labels.

    Every type's slug starts `qa-type-` and every category's `qa-cat-`. Menu
    items filed under one go first, labels and all - a test navigation is a
    `qa-cat-` category of the Menu Category type - and so do a test list's
    items, their answers and its fields, the posts filed under a test post
    category, with their custom fields, comments, reactions and labels, and
    the support tickets filed under a test support category.
    Parents are cut loose before the rows go: a parent pointer refuses to
    dangle.
    """
    test_menus = (
        "SELECT m.id FROM menus m JOIN categories c ON c.id = m.menu_category_id "
        "WHERE c.slug LIKE 'qa-cat-%'"
    )
    await session.execute(
        text(
            "DELETE FROM translations t USING menus m "
            f"WHERE m.id IN ({test_menus}) "
            "AND t.key LIKE 'labels.menu.' || replace(m.id::text, '-', '') || '.%'"
        )
    )
    await session.execute(
        text(f"UPDATE menus SET parent_id = NULL WHERE id IN ({test_menus})")
    )
    await session.execute(text(f"DELETE FROM menus WHERE id IN ({test_menus})"))

    test_list_items = (
        "SELECT i.id FROM list_items i JOIN categories c "
        "ON c.id = i.list_category_id WHERE c.slug LIKE 'qa-cat-%'"
    )
    test_list_fields = (
        "SELECT f.id FROM list_fields f JOIN categories c "
        "ON c.id = f.list_category_id WHERE c.slug LIKE 'qa-cat-%'"
    )
    await session.execute(
        text(
            "DELETE FROM translations t USING list_items i "
            f"WHERE i.id IN ({test_list_items}) "
            "AND t.key LIKE 'labels.list_item.' || replace(i.slug, '-', '_') || '.%'"
        )
    )
    # Answers go with their items (`CASCADE`), before the fields they answer.
    await session.execute(
        text(f"DELETE FROM list_items WHERE id IN ({test_list_items})")
    )
    await session.execute(
        text(
            "DELETE FROM translations t USING list_fields f "
            f"WHERE f.id IN ({test_list_fields}) "
            "AND t.key LIKE 'labels.list_field.' || replace(f.id::text, '-', '') "
            "|| '.%'"
        )
    )
    await session.execute(
        text(f"DELETE FROM list_fields WHERE id IN ({test_list_fields})")
    )

    test_posts = (
        "SELECT p.id FROM posts p JOIN categories c "
        "ON c.id = p.post_category_id WHERE c.slug LIKE 'qa-cat-%'"
    )
    await session.execute(
        text(
            "DELETE FROM translations t USING posts p "
            f"WHERE p.id IN ({test_posts}) "
            "AND t.key LIKE 'labels.post.' || replace(p.slug, '-', '_') || '.%'"
        )
    )
    # Custom fields, comments and reactions go with their posts (`CASCADE`).
    await session.execute(text(f"DELETE FROM posts WHERE id IN ({test_posts})"))

    # A ticket's thread, files and history go with it (`CASCADE`).
    await session.execute(text("""
            DELETE FROM support_tickets t USING categories c
            WHERE c.id = t.category_id AND c.slug LIKE 'qa-cat-%'
            """))

    await session.execute(
        text(
            "UPDATE categories SET parent_category_id = NULL "
            "WHERE slug LIKE 'qa-cat-%'"
        )
    )
    await session.execute(text("DELETE FROM categories WHERE slug LIKE 'qa-cat-%'"))
    await session.execute(
        text("DELETE FROM category_types WHERE slug LIKE 'qa-type-%'")
    )
    await session.execute(
        text(
            "DELETE FROM translations WHERE key LIKE 'labels.category.qa_cat_%' "
            "OR key LIKE 'labels.category_type.qa_type_%'"
        )
    )
    await session.commit()


async def remove_test_galleries(session: AsyncSession) -> None:
    """Delete the galleries tests made (slugs start `qa-gal-`) and their labels.

    Their items go with them, through the foreign key.
    """
    await session.execute(text("DELETE FROM galleries WHERE slug LIKE 'qa-gal-%'"))
    await session.execute(
        text("DELETE FROM translations WHERE key LIKE 'labels.gallery.qa\\_gal\\_%'")
    )
    await session.commit()


#: Prefix of the keys of the settings tests add.
QA_SETTING_PREFIX = "qa_"


async def remove_test_settings(session: AsyncSession) -> None:
    """Delete the settings tests added (keys start `qa_`) and their labels."""
    await session.execute(text("DELETE FROM settings WHERE key LIKE 'qa\\_%'"))
    await session.execute(
        text("DELETE FROM translations WHERE key LIKE 'labels.setting.qa\\_%'")
    )
    await session.commit()


async def remove_test_inquiries(session: AsyncSession) -> None:
    """Delete the contact inquiries tests sent: from `unique_email()`
    addresses, deleted ones included."""
    await session.execute(
        text("DELETE FROM contact_inquiries WHERE email LIKE :pattern"),
        {"pattern": f"%@{TEST_EMAIL_DOMAIN}"},
    )
    await session.commit()


async def remove_test_subscriptions(session: AsyncSession) -> None:
    """Delete the newsletter subscriptions tests made: `unique_email()`
    addresses, deleted ones included. Their activity entries stay: the log is
    append-only, and each test signs up from an address of its own."""
    await session.execute(
        text("DELETE FROM subscriptions WHERE email LIKE :pattern"),
        {"pattern": f"%@{TEST_EMAIL_DOMAIN}"},
    )
    await session.commit()


#: Prefix of the titles of the notifications tests send.
QA_NOTIFICATION_PREFIX = "qa-"


async def remove_test_notifications(session: AsyncSession) -> None:
    """Delete the notifications tests sent (titles start `qa-`), withdrawn
    ones included, with their labels. Their recipient rows go with them,
    through the foreign key."""
    await session.execute(text("""
            DELETE FROM translations t USING notifications n
            WHERE n.title LIKE 'qa-%'
              AND starts_with(
                  t.key,
                  'labels.notification.' || replace(n.id::text, '-', '') || '.'
              )
            """))
    await session.execute(text("DELETE FROM notifications WHERE title LIKE 'qa-%'"))
    await session.commit()


#: Prefix of the titles of the announcements tests write.
QA_ANNOUNCEMENT_PREFIX = "qa-"


async def remove_test_announcements(session: AsyncSession) -> None:
    """Delete the announcements tests wrote (titles start `qa-`), deleted
    ones included, with their labels. Their audience rows go with them,
    through the foreign key."""
    await session.execute(
        text("""
            DELETE FROM translations t USING announcements a
            WHERE a.title LIKE :pattern
              AND starts_with(
                  t.key,
                  'labels.announcement.' || replace(a.id::text, '-', '') || '.'
              )
            """),
        {"pattern": f"{QA_ANNOUNCEMENT_PREFIX}%"},
    )
    await session.execute(
        text("DELETE FROM announcements WHERE title LIKE :pattern"),
        {"pattern": f"{QA_ANNOUNCEMENT_PREFIX}%"},
    )
    await session.commit()


#: Prefix of the subjects of the support tickets tests raise.
QA_TICKET_PREFIX = "qa-"


async def remove_test_support_tickets(session: AsyncSession) -> None:
    """Delete the support tickets tests raised (subjects start `qa-`),
    deleted and merged ones included. Their thread, files, timeline and
    history go with them through the foreign keys; the files' bytes are in
    the temporary `PRIVATE_UPLOAD_DIR`. Their activity entries stay: the log
    is append-only."""
    await session.execute(
        text("DELETE FROM support_tickets WHERE subject LIKE :pattern"),
        {"pattern": f"{QA_TICKET_PREFIX}%"},
    )
    await session.commit()


async def remove_test_media(session: AsyncSession) -> None:
    """Delete the library rows of the files tests uploaded, and their labels.

    Categories and galleries still pointing at one let go through their
    foreign keys.
    """
    await session.execute(
        text(
            "DELETE FROM translations t USING media_files m "
            "WHERE m.file_name LIKE :prefix "
            "AND t.key LIKE 'labels.media\\_file.' "
            "|| replace(m.id::text, '-', '') || '.%'"
        ),
        {"prefix": f"{QA_FILE_PREFIX}%"},
    )
    await session.execute(
        text("DELETE FROM media_files WHERE file_name LIKE :prefix"),
        {"prefix": f"{QA_FILE_PREFIX}%"},
    )
    await session.commit()


# -- Endpoint coverage ----------------------------------------------------

#: `(method, path, status)` of every request the session's client made.
RECORDED_CALLS: list[tuple[str, str, int]] = []


class RecordingClient(TestClient):
    """The test client, noting every request it makes and how it was answered."""

    def request(self, method: str, url: Any, *args: Any, **kwargs: Any) -> Response:
        response = super().request(method, url, *args, **kwargs)
        RECORDED_CALLS.append(
            (method.upper(), response.request.url.path, response.status_code)
        )
        return response


@dataclass
class RunState:
    """What the session knows about itself, for the endpoint coverage check."""

    #: Every integration test file was collected, and nothing deselected.
    full_run: bool = False
    deselected: bool = False
    #: An integration test failed - coverage is not judged on a red run.
    failed: bool = False


RUN_STATE = pytest.StashKey[RunState]()
