"""server_status tests: the auth gate, the not-configured path, and the summary
shape built from canned Beszel records (no live hub or kvstore needed).

Run inside the container:  docker exec server_status python -m pytest -q tests
(pytest is not in requirements.txt; `pip install pytest` in the container first.)
"""
import os
import sys
import tempfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="server_status_test_")
os.environ["ADMIN_USERNAMES"] = "admin"

import app as app_module  # noqa: E402
import auth  # noqa: E402
import beszel  # noqa: E402
from db import init_db  # noqa: E402

init_db()

# Canned PocketBase responses, shaped like the live Beszel 0.21.2 hub's records.
SYSTEM = {"id": "sys1", "name": "vps", "status": "up", "updated": "2026-12-22 15:00:00Z",
          "info": {"v": "0.21.2", "u": 86400, "cpu": 12.5, "mp": 40.1, "dp": 55.0, "la": [0.5, 0.4, 0.3]}}
DETAILS = {"hostname": "vps-host", "os_name": "Ubuntu 25.04", "kernel": "6.14", "cpu": "Xeon",
           "cores": 8, "threads": 8}
STATS = {"stats": {"m": 15.6, "mu": 6.2, "d": 150.0, "du": 82.5, "b": [1000.0, 2000.0]}}
CONTAINERS = [{"name": "caddy", "image": "caddy:2", "status": "Up 6 weeks", "health": 0,
               "cpu": 0.3, "memory": 40.0}]


def fake_request(self, url, method="GET", body=None, token=None):
    if url.endswith("/auth-with-password"):
        return {"token": "tok"}
    for name, items in (("/systems/", [SYSTEM]), ("/system_details/", [DETAILS]),
                        ("/system_stats/", [STATS]), ("/containers/", CONTAINERS)):
        if name in url:
            return {"items": items}
    raise AssertionError(f"unexpected URL {url}")


@pytest.fixture
def client(monkeypatch):
    app_module.app.config["TESTING"] = True
    app_module._beszel._token = None
    with app_module.app.test_client() as c:
        yield c


def as_user(monkeypatch, username, iss="https://kvstore.mooc.ca"):
    monkeypatch.setattr(auth, "_kv_verify_token",
                        lambda header, url: (SimpleNamespace(username=username, iss=iss), None))


def set_creds(user, password):
    with app_module.app.app_context():
        db = app_module.get_db()
        for k, v in (("BESZEL_USER", user), ("BESZEL_PASSWORD", password)):
            db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (k, v))
        db.commit()


def test_health_is_public(client):
    assert client.get("/health").get_json() == {"ok": True}


def test_missing_token_rejected(client, monkeypatch):
    monkeypatch.setattr(auth, "_kv_verify_token",
                        lambda header, url: (None, ({"error": "Unauthorized"}, 401)))
    assert client.get("/admin/server").status_code == 401


def test_non_admin_forbidden(client, monkeypatch):
    as_user(monkeypatch, "someone")
    assert client.get("/admin/server").status_code == 403


def test_admin_from_untrusted_issuer_forbidden(client, monkeypatch):
    as_user(monkeypatch, "admin", iss="https://evil.example")
    assert client.get("/admin/server").status_code == 403


def test_not_configured(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("", "")
    r = client.get("/admin/server")
    assert r.status_code == 409
    assert r.get_json()["error"] == "not_configured"


def test_summary_shape(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "pw")
    monkeypatch.setattr(beszel.BeszelClient, "_request", fake_request)
    r = client.get("/admin/server")
    assert r.status_code == 200
    data = r.get_json()
    s = data["systems"][0]
    assert s["status"] == "up"
    assert s["host"]["hostname"] == "vps-host"
    assert s["memory"] == {"percent": 40.1, "used_gb": 6.2, "total_gb": 15.6}
    assert s["disk"]["used_gb"] == 82.5
    assert s["network_bytes_per_sec"] == {"sent": 1000.0, "recv": 2000.0}
    assert s["containers"][0]["name"] == "caddy"
    assert "warning" not in data


def test_no_visible_systems_warns(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "pw")
    monkeypatch.setattr(beszel.BeszelClient, "_request",
                        lambda self, url, **kw: {"token": "t"} if "auth-with" in url else {"items": []})
    data = client.get("/admin/server").get_json()
    assert data["systems"] == [] and "warning" in data


def test_beszel_down_is_502(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "pw")

    def boom(self, url, **kw):
        raise beszel.BeszelError("Beszel unreachable: refused")
    monkeypatch.setattr(beszel.BeszelClient, "_request", boom)
    assert client.get("/admin/server").status_code == 502


def test_password_never_returned_by_settings(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "supersecretpw")
    body = client.get("/admin/settings").get_data(as_text=True)
    assert "supersecretpw" not in body


def test_history_requires_admin(client, monkeypatch):
    as_user(monkeypatch, "someone")
    assert client.get("/admin/server/history").status_code == 403


def test_history_rejects_unknown_range(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "pw")
    assert client.get("/admin/server/history?range=99y").status_code == 400


def test_history_series(client, monkeypatch):
    as_user(monkeypatch, "admin")
    set_creds("ro@example.com", "pw")
    seen = []
    record = {"created": "2026-12-22 15:00:00.000Z",
              "stats": {"cpu": 3.5, "mp": 26.0, "dp": 54.2, "la": [0.3, 0.3, 0.3], "b": [100, 200]}}

    def fake(self, url, method="GET", body=None, token=None):
        seen.append(url)
        if url.endswith("/auth-with-password"):
            return {"token": "tok"}
        return {"items": [SYSTEM] if "/systems/" in url else [record]}
    monkeypatch.setattr(beszel.BeszelClient, "_request", fake)
    r = client.get("/admin/server/history?range=24h")
    assert r.status_code == 200
    data = r.get_json()
    assert data["range"] == "24h"
    assert data["systems"][0]["points"] == [{"t": "2026-12-22 15:00:00.000Z", "cpu": 3.5, "mem": 26.0,
                                             "disk": 54.2, "load1": 0.3, "sent": 100, "recv": 200}]
    # 24h reads Beszel's 20-minute aggregates, not the 1-minute ones
    assert any("type%3D%2720m%27" in u for u in seen)
