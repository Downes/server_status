"""Admin-only auth for server_status, following survey's issuer-aware pattern:
kvstore Bearer token verified via clist_kvstore_auth, then the username must be
in ADMIN_USERNAMES *and* the token's issuer in the trusted admin issuers."""
import os

from flask import request

from db import get_db
from clist_server_admin.sqlite import get_setting
from clist_kvstore_auth.sync import verify_token as _kv_verify_token

KVSTORE_URL = os.environ.get("KVSTORE_URL", "https://kvstore.mooc.ca")

ALLOWED_KVSTORE_URLS_DEFAULT = os.environ.get(
    "ALLOWED_KVSTORE_URLS", "https://kvstore.mooc.ca,https://kvstore.downes.ca"
)

ADMIN_USERNAMES = {u.strip() for u in os.environ.get("ADMIN_USERNAMES", "").split(",") if u.strip()}


def _allowed_admin_issuers():
    # Re-read on every call so an admin override via /admin/settings applies
    # without a restart.
    raw = get_setting(get_db(), "ALLOWED_KVSTORE_URLS", default=ALLOWED_KVSTORE_URLS_DEFAULT)
    return {u.strip() for u in raw.split(",") if u.strip()}


def verify_identity():
    """Returns (Identity, None) or (None, (body, status))."""
    return _kv_verify_token(request.headers.get("Authorization", ""), KVSTORE_URL)


def is_admin(identity):
    return identity.username in ADMIN_USERNAMES and identity.iss in _allowed_admin_issuers()


def verify_admin_token():
    """(username, err) adapter used by both /admin/settings and /admin/server.
    Every route in this app is admin-only, so this is the only gate."""
    identity, err = verify_identity()
    if err:
        return None, err
    if not is_admin(identity):
        return None, ({"error": "Forbidden"}, 403)
    return identity.username, None
