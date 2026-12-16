"""What an audit entry keeps: JSON-safe values, no secrets, only the change."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.modules.permissions.constants import DataScope
from app.shared.services.activity_log_service import (
    REDACTED,
    diff,
    is_sensitive,
    jsonable,
    snapshot,
)
from tests.unit.factories import make_role, make_user


@pytest.mark.parametrize(
    "field",
    ["password", "password_hash", "new_password", "refresh_token", "otp_code", "PIN"],
)
def test_secret_fields_are_recognised(field: str) -> None:
    assert is_sensitive(field)


@pytest.mark.parametrize("field", ["email", "first_name", "status", "level"])
def test_ordinary_fields_are_not(field: str) -> None:
    assert not is_sensitive(field)


def test_values_become_json_safe() -> None:
    user_id = uuid.uuid4()
    moment = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)

    assert jsonable(user_id) == str(user_id)
    assert jsonable(moment) == "2026-12-16T09:30:00+00:00"
    assert jsonable(date(2026, 12, 16)) == "2026-12-16"
    assert jsonable(DataScope.OWN) == "own"
    assert jsonable(Decimal("1.5")) == 1.5
    assert jsonable({"ids": (user_id,)}) == {"ids": [str(user_id)]}


def test_a_snapshot_hides_secrets_and_skips_noise() -> None:
    picture = snapshot(
        {"id": 1, "email": "a@b.c", "password_hash": "$2b$...", "updated_at": "x"}
    )

    assert picture == {"email": "a@b.c", "password_hash": REDACTED}


def test_a_snapshot_of_a_model_reads_its_columns_only() -> None:
    user = make_user(make_role(level=50))
    user.password_hash = "$2b$12$secret"

    picture = snapshot(user)

    assert picture["email"] == user.email
    assert picture["password_hash"] == REDACTED
    assert "roles" not in picture  # relationships are never followed
    assert "id" not in picture


def test_a_snapshot_can_be_narrowed() -> None:
    role = make_role("editor", level=50)

    assert snapshot(role, fields=["slug", "level"]) == {"slug": "editor", "level": 50}
    assert "level" not in snapshot(role, exclude=["level"])


def test_nothing_snapshots_to_nothing() -> None:
    assert snapshot(None) == {}


def test_a_diff_keeps_only_what_changed() -> None:
    before = {"name": "Editor", "level": 50, "description": None}
    after = {"name": "Senior editor", "level": 50, "description": None}

    assert diff(before, after) == ({"name": "Editor"}, {"name": "Senior editor"})


def test_a_field_on_one_side_only_counts_as_changed() -> None:
    assert diff({"a": 1}, {"b": 2}) == ({"a": 1}, {"b": 2})
    assert diff({"a": 1}, {"a": 1}) == ({}, {})
