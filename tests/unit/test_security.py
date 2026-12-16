"""Passwords and tokens: what `app/core/security.py` promises."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import settings
from app.core.constants import TokenType
from app.core.security import (
    BCRYPT_MAX_BYTES,
    InvalidTokenError,
    PasswordTooLongError,
    TokenExpiredError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    otp_fingerprint,
    token_fingerprint,
    verify_password,
)

# -- Passwords ------------------------------------------------------------


def test_a_password_verifies_against_its_own_hash_only() -> None:
    stored = hash_password("correct horse battery")

    assert stored != "correct horse battery"
    assert verify_password("correct horse battery", stored)
    assert not verify_password("correct horse battery!", stored)


def test_an_account_without_a_password_never_verifies() -> None:
    assert not verify_password("anything", None)
    assert not verify_password("anything", "")


def test_a_malformed_hash_fails_instead_of_raising() -> None:
    assert not verify_password("anything", "not-a-bcrypt-hash")


def test_a_password_past_bcrypts_limit_is_refused() -> None:
    """bcrypt ignores what follows 72 bytes; two passwords must not collide."""
    with pytest.raises(PasswordTooLongError):
        hash_password("x" * (BCRYPT_MAX_BYTES + 1))


def test_the_limit_counts_bytes_not_characters() -> None:
    with pytest.raises(PasswordTooLongError):
        hash_password("অ" * 25)  # 25 characters, 75 bytes


# -- Tokens ---------------------------------------------------------------


def test_an_access_token_decodes_to_what_it_claims() -> None:
    user_id = uuid.uuid4()
    token, issued = create_access_token(user_id)

    claims = decode_token(token, TokenType.ACCESS)

    assert claims.subject == user_id
    assert claims.token_type is TokenType.ACCESS
    assert claims.token_id == issued.token_id
    assert claims.expires_at > claims.issued_at


def test_a_refresh_token_is_not_an_access_token() -> None:
    token, _ = create_refresh_token(uuid.uuid4())

    with pytest.raises(InvalidTokenError):
        decode_token(token, TokenType.ACCESS)


def test_each_token_has_its_own_id() -> None:
    user_id = uuid.uuid4()

    assert create_access_token(user_id)[1].token_id != (
        create_access_token(user_id)[1].token_id
    )


def _signed(payload: dict, secret: str | None = None) -> str:
    return jwt.encode(
        payload,
        secret or settings.secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def _payload(**overrides: object) -> dict:
    now = datetime.now(UTC)
    return {
        "sub": str(uuid.uuid4()),
        "jti": uuid.uuid4().hex,
        "type": TokenType.ACCESS.value,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        **overrides,
    }


def test_an_expired_token_says_so() -> None:
    past = datetime.now(UTC) - timedelta(hours=1)

    with pytest.raises(TokenExpiredError):
        decode_token(_signed(_payload(iat=past, exp=past + timedelta(minutes=5))))


def test_a_token_signed_with_another_key_is_refused() -> None:
    with pytest.raises(InvalidTokenError):
        decode_token(_signed(_payload(), secret="x" * 64))


def test_an_unsigned_token_is_refused() -> None:
    unsigned = jwt.encode(_payload(), key=None, algorithm="none")

    with pytest.raises(InvalidTokenError):
        decode_token(unsigned)


@pytest.mark.parametrize("missing", ["sub", "jti", "type", "iat", "exp"])
def test_every_required_claim_is_required(missing: str) -> None:
    payload = _payload()
    del payload[missing]

    with pytest.raises(InvalidTokenError):
        decode_token(_signed(payload))


@pytest.mark.parametrize(
    "overrides", [{"type": "magic"}, {"sub": "not-a-uuid"}], ids=["type", "subject"]
)
def test_a_token_with_nonsense_claims_is_refused(overrides: dict) -> None:
    with pytest.raises(InvalidTokenError):
        decode_token(_signed(_payload(**overrides)))


# -- Fingerprints ---------------------------------------------------------


def test_fingerprints_are_stable_and_reveal_nothing() -> None:
    assert token_fingerprint("abc") == token_fingerprint("abc")
    assert "abc" not in token_fingerprint("abc")


def test_a_one_time_code_is_bound_to_its_owner() -> None:
    assert otp_fingerprint("user-1", "123456") == otp_fingerprint("user-1", "123456")
    assert otp_fingerprint("user-1", "123456") != otp_fingerprint("user-2", "123456")
