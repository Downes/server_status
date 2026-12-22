"""status.mooc.ca — admin-only server status for CList's Admin "Server" view.

Reads the internal Beszel hub (apps/beszel, reachable only on the private
beszel_internal Docker network) with a readonly Beszel account, and returns a
compact JSON summary. The Beszel credentials never reach the browser: they are
stored as sensitive clist-server-admin settings and used only server-side.
"""
import os

from flask import Flask, jsonify, request

from auth import ALLOWED_KVSTORE_URLS_DEFAULT, verify_admin_token
from beszel import BeszelClient, BeszelError
from db import close_db, get_db
from clist_server_admin.sqlite import SettingField, get_setting, register_admin_settings_routes

app = Flask(__name__)
app.teardown_appcontext(close_db)

BESZEL_URL_DEFAULT = os.environ.get("BESZEL_URL", "http://beszel:8090")

SETTINGS_SCHEMA = [
    SettingField(
        key="BESZEL_URL", label="Beszel hub URL", type="url", sensitive=False, validate=None,
        help="Internal address of the Beszel hub. Default http://beszel:8090 (the hub "
             "container on the private beszel_internal network). Not a public URL.",
    ),
    SettingField(
        key="BESZEL_USER", label="Beszel readonly user (email)", type="text", sensitive=False, validate=None,
        help="Email of a Beszel user with the 'readonly' role. That user must also be "
             "added to the monitored system's user list in the Beszel hub, or no data "
             "will be visible.",
    ),
    SettingField(
        key="BESZEL_PASSWORD", label="Beszel readonly password", type="secret", sensitive=True, validate=None,
        help="Password for the readonly Beszel user above. Used only by this server "
             "to read the hub; never sent to the browser.",
    ),
    SettingField(
        key="ALLOWED_KVSTORE_URLS", label="Allowed KVStore URLs", type="text", sensitive=False, validate=None,
        help="Comma-separated kvstore instances trusted to vouch for an admin "
             "(ADMIN_USERNAMES). Every endpoint of this app is admin-only.",
    ),
]

SETTINGS_DEFAULTS = {
    "BESZEL_URL": BESZEL_URL_DEFAULT,
    "BESZEL_USER": "",
    "BESZEL_PASSWORD": "",
    "ALLOWED_KVSTORE_URLS": ALLOWED_KVSTORE_URLS_DEFAULT,
}

# One client per worker process, so its cached Beszel token is reused across requests.
_beszel = BeszelClient()


@app.route("/health")
def health():
    # Liveness only — reveals nothing about the server.
    return jsonify({"ok": True})


@app.route("/admin/server")
def admin_server():
    """Admin-only summary of host + container stats from Beszel."""
    _username, err = verify_admin_token()
    if err:
        body, status = err
        return jsonify(body), status

    db = get_db()
    url = get_setting(db, "BESZEL_URL", default=BESZEL_URL_DEFAULT)
    user = get_setting(db, "BESZEL_USER", default="")
    password = get_setting(db, "BESZEL_PASSWORD", default="")
    if not user or not password:
        # 409 = this app is reachable but not configured yet; CList shows a
        # "set the Beszel credentials" message instead of a generic error.
        return jsonify({
            "error": "not_configured",
            "message": "Beszel readonly credentials are not set. Enter them in this app's admin settings.",
        }), 409

    try:
        summary = _beszel.summary(url, user, password)
    except BeszelError as err:
        app.logger.warning("Beszel query failed: %s", err)
        return jsonify({"error": "beszel_unavailable", "message": str(err)}), 502

    if not summary["systems"]:
        summary["warning"] = ("The readonly user can see no systems. In the Beszel hub, "
                              "add this user to the system's user list.")
    return jsonify(summary)


@app.route("/admin/server/history")
def admin_server_history():
    """Admin-only chart series (CPU, memory, disk, load, network) from Beszel."""
    _username, err = verify_admin_token()
    if err:
        body, status = err
        return jsonify(body), status

    range_key = request.args.get("range", "1h")
    if range_key not in BeszelClient.HISTORY_RANGES:
        return jsonify({"error": "bad_range", "message": "range must be one of: "
                        + ", ".join(BeszelClient.HISTORY_RANGES)}), 400

    db = get_db()
    url = get_setting(db, "BESZEL_URL", default=BESZEL_URL_DEFAULT)
    user = get_setting(db, "BESZEL_USER", default="")
    password = get_setting(db, "BESZEL_PASSWORD", default="")
    if not user or not password:
        return jsonify({
            "error": "not_configured",
            "message": "Beszel readonly credentials are not set. Enter them in this app's admin settings.",
        }), 409

    try:
        return jsonify(_beszel.history(url, user, password, range_key))
    except BeszelError as err:
        app.logger.warning("Beszel history query failed: %s", err)
        return jsonify({"error": "beszel_unavailable", "message": str(err)}), 502


register_admin_settings_routes(app, SETTINGS_SCHEMA, get_db, verify_admin_token, SETTINGS_DEFAULTS)
