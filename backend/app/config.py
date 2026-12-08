"""Runtime settings, read from environment variables each time they are needed
(so tests can switch modes with monkeypatch).

AUTH_MODE            demo (default) | oidc
ENABLE_DEMO_RESET    1 to expose POST /api/admin/reset-demo (demo mode only). Off by default.
MAX_UPLOAD_MB        largest CSV accepted by the import preview (default 5)
MAX_IMPORT_ROWS      most data rows in one CSV (default 50000)

OIDC settings (AUTH_MODE=oidc):
OIDC_ISSUER          e.g. https://login.example.com/realms/plant  (discovery at /.well-known/openid-configuration)
OIDC_CLIENT_ID       the SPA's public client id (used by the UI for the PKCE login)
OIDC_AUDIENCE        expected `aud` of the access token (default: OIDC_CLIENT_ID)
OIDC_SCOPES          default "openid profile email"
OIDC_USERNAME_CLAIM  default "preferred_username" (falls back to "email", then "sub")
OIDC_ROLE_CLAIM      default "groups" (a list or a space/comma separated string)
OIDC_APPROVER_GROUPS comma-separated group names that map to approver
OIDC_ANALYST_GROUPS  comma-separated group names that map to analyst (anyone else is viewer)
"""
from __future__ import annotations

import os


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _list(name: str) -> list[str]:
    return [x.strip() for x in _env(name).split(",") if x.strip()]


def auth_mode() -> str:
    mode = _env("AUTH_MODE", "demo").lower()
    if mode not in ("demo", "oidc"):
        raise RuntimeError(f"AUTH_MODE must be 'demo' or 'oidc', got {mode!r}")
    return mode


def demo_reset_enabled() -> bool:
    return auth_mode() == "demo" and _env("ENABLE_DEMO_RESET") in ("1", "true", "yes")


def _num(name: str, default: float) -> float:
    try:
        v = float(_env(name) or default)
    except ValueError:
        raise RuntimeError(f"{name} must be a number")
    if v <= 0:
        raise RuntimeError(f"{name} must be positive")
    return v


def max_upload_bytes() -> int:
    return int(_num("MAX_UPLOAD_MB", 5) * 1024 * 1024)


def max_import_rows() -> int:
    return int(_num("MAX_IMPORT_ROWS", 50000))


def max_request_bytes() -> int:
    """Any request body. A CSV is sent inside JSON, where escaping can grow it (a quote becomes \\",
    a newline \\n), so allow twice the upload limit plus room for the envelope."""
    return 2 * max_upload_bytes() + 64 * 1024


class OIDC:
    @staticmethod
    def issuer() -> str:
        return _env("OIDC_ISSUER").rstrip("/")

    @staticmethod
    def client_id() -> str:
        return _env("OIDC_CLIENT_ID")

    @staticmethod
    def audience() -> str:
        return _env("OIDC_AUDIENCE") or _env("OIDC_CLIENT_ID")

    @staticmethod
    def scopes() -> str:
        return _env("OIDC_SCOPES", "openid profile email")

    @staticmethod
    def username_claim() -> str:
        return _env("OIDC_USERNAME_CLAIM", "preferred_username")

    @staticmethod
    def role_claim() -> str:
        return _env("OIDC_ROLE_CLAIM", "groups")

    @staticmethod
    def approver_groups() -> list[str]:
        return _list("OIDC_APPROVER_GROUPS")

    @staticmethod
    def analyst_groups() -> list[str]:
        return _list("OIDC_ANALYST_GROUPS")
