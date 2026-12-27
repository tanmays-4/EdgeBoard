"""Request identity: the anonymous per-browser wallet id and the optional admin token.

Per-browser wallets: the frontend creates a random id once (crypto.randomUUID, kept in
localStorage) and sends it as X-EdgeBoard-User. Each id gets its own P500 paper wallet. This
is not authentication: the id is a bearer key for a wallet of virtual units, nothing more.
Requests without a valid id share the default wallet "me" (scripts, curl, older clients).

Admin token: when ADMIN_TOKEN is set, admin endpoints require X-Admin-Token to match
(constant-time comparison). The token is never logged or returned.
"""

from __future__ import annotations

import hmac
import re

from fastapi import Header, HTTPException

from app.core.config import get_settings

DEFAULT_USER = "me"
_USER_RE = re.compile(r"^[A-Za-z0-9-]{16,36}$")


def current_user(x_edgeboard_user: str | None = Header(None)) -> str:
    """The wallet owner for this request: the browser's id when well formed, else "me"."""
    if x_edgeboard_user and _USER_RE.fullmatch(x_edgeboard_user):
        return x_edgeboard_user.lower()
    return DEFAULT_USER


def require_admin(x_admin_token: str | None = Header(None)) -> None:
    """Dependency: allow when no ADMIN_TOKEN is configured, else require a matching header."""
    token = get_settings().admin_token
    if token is None:
        return
    if not x_admin_token or not hmac.compare_digest(x_admin_token.encode(), token.get_secret_value().encode()):
        raise HTTPException(401, "admin token required (X-Admin-Token)")
