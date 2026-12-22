"""Read-only client for the internal Beszel hub (PocketBase REST API).

Logs in as a Beszel `readonly` user, caches the auth token in-process, and
condenses the hub's raw records into the compact summary CList's Admin
"Server" view renders. Beszel's record shapes are not a stable API ("may change
in minor releases"), so every field read here goes through .get() and the
summary degrades to nulls rather than raising on a missing field.

Field meanings below were taken from the live hub (Beszel 0.21.2) on 2026-12-22.
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

# PocketBase tokens last days; re-login a bit before ours could plausibly expire
# so a long-lived worker never sends a stale token.
_TOKEN_TTL_SECONDS = 6 * 3600
_HTTP_TIMEOUT = 8


class BeszelError(Exception):
    """Raised when the hub is unreachable, rejects our login, or misbehaves."""


class BeszelClient:
    def __init__(self):
        self._token = None
        self._token_key = None  # (url, user, password) the token was issued for
        self._token_time = 0.0

    # ------------------------------------------------------------ transport

    def _request(self, url, method="GET", body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", token)
        try:
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
                return json.loads(resp.read().decode() or "null")
        except urllib.error.HTTPError as err:
            raise BeszelError(f"Beszel returned HTTP {err.code} for {urllib.parse.urlsplit(url).path}") from err
        except (urllib.error.URLError, TimeoutError, ValueError) as err:
            raise BeszelError(f"Beszel unreachable: {err}") from err

    def _login(self, base, user, password):
        result = self._request(
            f"{base}/api/collections/users/auth-with-password",
            method="POST",
            body={"identity": user, "password": password},
        )
        token = (result or {}).get("token")
        if not token:
            raise BeszelError("Beszel login returned no token")
        return token

    def _token_for(self, base, user, password, force=False):
        key = (base, user, password)
        fresh = time.time() - self._token_time < _TOKEN_TTL_SECONDS
        if force or not self._token or self._token_key != key or not fresh:
            self._token = self._login(base, user, password)
            self._token_key = key
            self._token_time = time.time()
        return self._token

    def _list(self, base, user, password, collection, **params):
        """GET one page of a collection's records, re-logging in once on 401/403
        in case the hub restarted or the admin changed the readonly password."""
        query = urllib.parse.urlencode(params)
        url = f"{base}/api/collections/{collection}/records" + (f"?{query}" if query else "")
        try:
            return self._request(url, token=self._token_for(base, user, password))
        except BeszelError as err:
            if "HTTP 401" not in str(err) and "HTTP 403" not in str(err):
                raise
            return self._request(url, token=self._token_for(base, user, password, force=True))

    # ------------------------------------------------------------ summary

    def summary(self, base, user, password):
        base = base.rstrip("/")
        systems = (self._list(base, user, password, "systems", perPage=50) or {}).get("items", [])
        return {
            "generated": int(time.time()),
            "systems": [self._system_summary(base, user, password, s) for s in systems],
        }

    # Chart range -> (Beszel aggregate record type, seconds of history). Beszel
    # keeps 1m records ~1h and 20m records ~24h, so each range reads the finest
    # type that still covers it.
    HISTORY_RANGES = {"1h": ("1m", 3600), "24h": ("20m", 86400)}

    def history(self, base, user, password, range_key):
        """Time series for CList's small charts: one compact point per Beszel
        aggregate record, oldest first, for every visible system."""
        record_type, seconds = self.HISTORY_RANGES[range_key]
        base = base.rstrip("/")
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - seconds))
        systems = (self._list(base, user, password, "systems", perPage=50) or {}).get("items", [])
        result = []
        for system in systems:
            items = (self._list(
                base, user, password, "system_stats",
                filter=f"system='{system.get('id', '')}' && type='{record_type}' && created>='{since}'",
                sort="created", perPage=500, fields="created,stats",
            ) or {}).get("items", [])
            result.append({"name": system.get("name"), "points": [_history_point(i) for i in items]})
        return {"generated": int(time.time()), "range": range_key, "systems": result}

    def _system_summary(self, base, user, password, system):
        sid = system.get("id", "")
        info = system.get("info") or {}
        flt = f"system='{sid}'"

        details = (self._list(base, user, password, "system_details", filter=flt, perPage=1) or {}).get("items", [])
        details = details[0] if details else {}

        # Latest 1-minute sample carries absolute memory/disk sizes the
        # systems.info snapshot doesn't.
        stats_items = (self._list(
            base, user, password, "system_stats",
            filter=f"{flt} && type='1m'", sort="-created", perPage=1,
        ) or {}).get("items", [])
        stats = (stats_items[0].get("stats") if stats_items else None) or {}

        containers = (self._list(
            base, user, password, "containers", filter=flt, sort="name", perPage=500,
        ) or {}).get("items", [])

        net = stats.get("b") if isinstance(stats.get("b"), list) else [None, None]
        return {
            "name": system.get("name"),
            "status": system.get("status"),            # "up" / "down" / "paused" / "pending"
            "updated": system.get("updated"),
            "agent_version": info.get("v"),
            "host": {
                "hostname": details.get("hostname"),
                "os": details.get("os_name"),
                "kernel": details.get("kernel"),
                "cpu_model": details.get("cpu"),
                "cores": details.get("cores"),
                "threads": details.get("threads"),
            },
            "uptime_seconds": info.get("u"),
            "cpu_percent": info.get("cpu"),
            "load_avg": info.get("la"),                # [1m, 5m, 15m]
            "memory": {
                "percent": info.get("mp"),
                "used_gb": stats.get("mu"),
                "total_gb": stats.get("m"),
            },
            "disk": {
                "percent": info.get("dp"),
                "used_gb": stats.get("du"),
                "total_gb": stats.get("d"),
            },
            # Bytes/second averaged over the latest 1-minute sample.
            "network_bytes_per_sec": {"sent": net[0] if len(net) > 0 else None,
                                      "recv": net[1] if len(net) > 1 else None},
            "containers": [
                {
                    "name": c.get("name"),
                    "image": c.get("image"),
                    "status": c.get("status"),         # e.g. "Up 6 weeks"
                    "health": c.get("health"),         # Beszel health code (0 = no healthcheck)
                    "cpu_percent": c.get("cpu"),
                    "memory_mb": c.get("memory"),
                }
                for c in containers
            ],
        }


def _history_point(record):
    """Reduce one system_stats record to the few numbers the charts draw."""
    stats = record.get("stats") or {}
    net = stats.get("b") if isinstance(stats.get("b"), list) else []
    load = stats.get("la") if isinstance(stats.get("la"), list) else []
    return {
        "t": record.get("created"),
        "cpu": stats.get("cpu"),
        "mem": stats.get("mp"),
        "disk": stats.get("dp"),
        "load1": load[0] if load else None,
        "sent": net[0] if len(net) > 0 else None,   # bytes/second
        "recv": net[1] if len(net) > 1 else None,
    }
