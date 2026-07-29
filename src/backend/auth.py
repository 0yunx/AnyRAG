"""Static account authentication and server-owned workspace resolution."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal, Mapping

import bcrypt
import jwt

_ALGORITHM = "HS256"
_BCRYPT_PREFIX = "{bcrypt}"
_TOKEN_LIFETIME = timedelta(hours=24)
_RENEWAL_WINDOW = timedelta(hours=1)
_PUBLIC_PATHS = frozenset(
    {
        "/auth/config",
        "/login",
        "/health",
        "/api/health",
        "/health/live",
        "/health/ready",
        "/docs",
        "/redoc",
        "/openapi.json",
    }
)


class AuthConfigurationError(ValueError):
    """Raised when static authentication configuration is invalid."""


class AuthenticationError(ValueError):
    """Raised for every invalid credential or bearer-token outcome."""


@dataclass(frozen=True)
class AuthAccount:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class AuthSettings:
    accounts: tuple[AuthAccount, ...]
    token_secret: str = field(repr=False)
    default_account: str | None
    whitelist_paths: tuple[str, ...]

    @property
    def configured(self) -> bool:
        return bool(self.accounts)

    @property
    def account_map(self) -> Mapping[str, str]:
        return {account.username: account.password for account in self.accounts}


@dataclass(frozen=True)
class Principal:
    username: str
    role: Literal["user", "guest"]
    expires_at: datetime
    metadata: Mapping[str, object]


def parse_auth_settings(
    *,
    auth_accounts: str,
    token_secret: str | None,
    default_account: str | None,
    whitelist_paths: str,
) -> AuthSettings:
    accounts: list[AuthAccount] = []
    usernames: set[str] = set()
    if auth_accounts.strip():
        for raw_entry in auth_accounts.split(","):
            username, separator, password = raw_entry.partition(":")
            username = username.strip()
            if not separator or not username or not password:
                raise AuthConfigurationError(
                    "AUTH_ACCOUNTS must use comma-separated username:password entries."
                )
            if username in usernames:
                raise AuthConfigurationError("AUTH_ACCOUNTS contains a duplicate username.")
            usernames.add(username)
            accounts.append(AuthAccount(username, password))

    secret = token_secret.strip() if token_secret else ""
    if accounts and not secret:
        raise AuthConfigurationError("TOKEN_SECRET is required when AUTH_ACCOUNTS is configured.")
    if not secret:
        secret = secrets.token_urlsafe(32)

    normalized_default = default_account.strip() if default_account else None
    if normalized_default and normalized_default not in usernames:
        raise AuthConfigurationError("AUTH_DEFAULT_ACCOUNT must name a configured account.")

    whitelist: list[str] = []
    for raw_path in whitelist_paths.split(","):
        path = raw_path.strip()
        if not path:
            continue
        if not path.startswith("/") or ("*" in path and not path.endswith("/*")):
            raise AuthConfigurationError(
                "WHITELIST_PATHS entries must be absolute paths or end with /*."
            )
        whitelist.append(path)

    return AuthSettings(tuple(accounts), secret, normalized_default, tuple(whitelist))


class AuthHandler:
    def __init__(self, settings: AuthSettings) -> None:
        self.settings = settings
        self._accounts = settings.account_map

    @property
    def configured(self) -> bool:
        return self.settings.configured

    def verify_password(self, username: str, plain_password: str) -> bool:
        stored = self._accounts.get(username)
        if stored is None:
            return False
        if stored.startswith(_BCRYPT_PREFIX):
            try:
                return bcrypt.checkpw(
                    plain_password.encode("utf-8"),
                    stored.removeprefix(_BCRYPT_PREFIX).encode("ascii"),
                )
            except (ValueError, UnicodeError):
                return False
        return secrets.compare_digest(plain_password, stored)

    def authenticate(self, username: str, password: str) -> Principal:
        if not self.configured or not self.verify_password(username, password):
            raise AuthenticationError("Invalid credentials.")
        return self._principal(username=username, role="user", now=datetime.now(UTC))

    def guest_principal(self, *, now: datetime | None = None) -> Principal:
        if self.configured:
            raise AuthenticationError("Guest access is disabled.")
        return self._principal(username="guest", role="guest", now=now or datetime.now(UTC))

    def public_principal(self, *, now: datetime | None = None) -> Principal:
        """Identify an explicitly public request without issuing a guest token."""
        return self._principal(username="guest", role="guest", now=now or datetime.now(UTC))

    def create_token(self, principal: Principal, *, now: datetime | None = None) -> str:
        issued_at = now or datetime.now(UTC)
        expires_at = issued_at + _TOKEN_LIFETIME
        return jwt.encode(
            {
                "sub": principal.username,
                "role": principal.role,
                "iat": int(issued_at.timestamp()),
                "exp": int(expires_at.timestamp()),
                "metadata": dict(principal.metadata),
            },
            self.settings.token_secret,
            algorithm=_ALGORITHM,
        )

    def validate_token(self, token: str, *, now: datetime | None = None) -> Principal:
        current_time = now or datetime.now(UTC)
        try:
            payload = jwt.decode(
                token,
                self.settings.token_secret,
                algorithms=[_ALGORITHM],
                options={"verify_exp": False, "verify_iat": False},
            )
            username = payload["sub"]
            role = payload["role"]
            issued_at = datetime.fromtimestamp(payload["iat"], UTC)
            expires_at = datetime.fromtimestamp(payload["exp"], UTC)
            metadata = payload.get("metadata", {})
        except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError) as error:
            raise AuthenticationError("Invalid bearer token.") from error

        if not isinstance(username, str):
            raise AuthenticationError("Invalid bearer token.")
        expected_role: Literal["user", "guest"] = "user" if self.configured else "guest"
        allowed_username = username in self._accounts if self.configured else username == "guest"
        if (
            role != expected_role
            or not allowed_username
            or not isinstance(metadata, dict)
            or current_time < issued_at
            or current_time >= expires_at
        ):
            raise AuthenticationError("Invalid bearer token.")
        return Principal(username, expected_role, expires_at, metadata)

    def should_renew(self, principal: Principal, *, now: datetime | None = None) -> bool:
        current_time = now or datetime.now(UTC)
        return current_time < principal.expires_at <= current_time + _RENEWAL_WINDOW

    def workspace_for(self, principal: Principal, *, base_workspace_id: str) -> str:
        if principal.role == "guest" or principal.username == self.settings.default_account:
            return base_workspace_id
        return self.workspace_for_username(principal.username, base_workspace_id=base_workspace_id)

    def workspace_for_username(self, username: str, *, base_workspace_id: str) -> str:
        if username == self.settings.default_account:
            return base_workspace_id
        digest = sha256(username.encode("utf-8")).hexdigest()[:24]
        return f"account-{digest}"

    def is_public_path(self, path: str) -> bool:
        if path in _PUBLIC_PATHS:
            return True
        return any(
            path == configured
            or (configured.endswith("/*") and path.startswith(configured[:-1]))
            for configured in self.settings.whitelist_paths
        )

    @staticmethod
    def _principal(
        *, username: str, role: Literal["user", "guest"], now: datetime
    ) -> Principal:
        return Principal(
            username=username,
            role=role,
            expires_at=now + _TOKEN_LIFETIME,
            metadata={"auth_mode": "enabled" if role == "user" else "disabled"},
        )
