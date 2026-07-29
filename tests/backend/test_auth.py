"""Static authentication stays deterministic and independent of FastAPI."""

from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
import pytest

from backend.auth import (
    AuthConfigurationError,
    AuthHandler,
    AuthenticationError,
    parse_auth_settings,
)


def _settings(**overrides: str | None):
    values: dict[str, str | None] = {
        "auth_accounts": "admin:admin123,user1:secret:with-colon",
        "token_secret": "test-token-secret-at-least-32-bytes",
        "default_account": "admin",
        "whitelist_paths": "/public,/demo/*",
    }
    values.update(overrides)
    return parse_auth_settings(**values)  # type: ignore[arg-type]


def test_parse_accounts_and_verify_plaintext_and_bcrypt_passwords() -> None:
    hashed = bcrypt.hashpw(b"strong-password", bcrypt.gensalt(rounds=4)).decode("ascii")
    handler = AuthHandler(
        _settings(
            auth_accounts=f"plain:value:with-colon,hashed:{{bcrypt}}{hashed}",
            default_account=None,
        )
    )

    assert handler.verify_password("plain", "value:with-colon")
    assert handler.verify_password("hashed", "strong-password")
    assert not handler.verify_password("hashed", "wrong")
    assert not handler.verify_password("missing", "strong-password")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"auth_accounts": "invalid"}, "username:password"),
        ({"auth_accounts": "same:one,same:two"}, "duplicate"),
        ({"token_secret": ""}, "TOKEN_SECRET"),
        ({"default_account": "missing"}, "AUTH_DEFAULT_ACCOUNT"),
        ({"whitelist_paths": "relative"}, "WHITELIST_PATHS"),
        ({"whitelist_paths": "/api/*/bad"}, "WHITELIST_PATHS"),
    ],
)
def test_invalid_configuration_fails_safely(
    overrides: dict[str, str | None], message: str
) -> None:
    with pytest.raises(AuthConfigurationError, match=message):
        _settings(**overrides)


def test_token_claims_expiry_renewal_and_unknown_account_rejection() -> None:
    handler = AuthHandler(_settings())
    issued_at = datetime(2026, 7, 27, 8, tzinfo=UTC)
    principal = handler.authenticate("user1", "secret:with-colon")
    token = handler.create_token(principal, now=issued_at)
    payload = jwt.decode(
        token,
        handler.settings.token_secret,
        algorithms=["HS256"],
        options={"verify_exp": False, "verify_iat": False},
    )

    assert payload["sub"] == "user1"
    assert payload["role"] == "user"
    assert payload["metadata"] == {"auth_mode": "enabled"}
    assert payload["exp"] - payload["iat"] == 24 * 60 * 60

    current = handler.validate_token(token, now=issued_at + timedelta(hours=23, minutes=1))
    assert handler.should_renew(current, now=issued_at + timedelta(hours=23, minutes=1))
    assert not handler.should_renew(current, now=issued_at + timedelta(hours=22))
    with pytest.raises(AuthenticationError):
        handler.validate_token(token, now=issued_at + timedelta(hours=24))

    removed_handler = AuthHandler(_settings(auth_accounts="admin:admin123"))
    with pytest.raises(AuthenticationError):
        removed_handler.validate_token(token, now=issued_at + timedelta(hours=1))


def test_workspace_resolution_and_public_path_boundaries() -> None:
    handler = AuthHandler(_settings())
    admin = handler.authenticate("admin", "admin123")
    user = handler.authenticate("user1", "secret:with-colon")

    assert handler.workspace_for(admin, base_workspace_id="default") == "default"
    assert handler.workspace_for(user, base_workspace_id="default").startswith("account-")
    assert handler.workspace_for(user, base_workspace_id="default") != "default"
    assert handler.is_public_path("/login")
    assert handler.is_public_path("/public")
    assert handler.is_public_path("/demo/item")
    assert not handler.is_public_path("/demo")
    assert not handler.is_public_path("/public/child")


def test_guest_mode_uses_ephemeral_secret_and_base_workspace() -> None:
    handler = AuthHandler(
        parse_auth_settings(
            auth_accounts="",
            token_secret=None,
            default_account=None,
            whitelist_paths="",
        )
    )
    now = datetime(2026, 7, 27, 8, tzinfo=UTC)
    guest = handler.guest_principal(now=now)
    token = handler.create_token(guest, now=now)

    validated = handler.validate_token(token, now=now + timedelta(minutes=1))
    assert validated.role == "guest"
    assert handler.workspace_for(validated, base_workspace_id="default") == "default"
    with pytest.raises(AuthenticationError):
        handler.authenticate("guest", "")
