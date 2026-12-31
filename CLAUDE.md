# server_status — status.mooc.ca

Admin-only JSON API that reads the internal Beszel hub (`/srv/apps/beszel`) and
returns a compact host + container summary for CList's Admin → "Server" view.
Python/Flask, gunicorn on port 8087, container `server_status`.

## Endpoints
| Route | Auth | Purpose |
|---|---|---|
| `GET /health` | none | liveness only (`{"ok": true}`), reveals nothing |
| `GET /admin/server` | admin | Beszel summary: `{generated, systems:[{name, status, host{...}, cpu_percent, load_avg, memory{percent,used_gb,total_gb}, disk{...}, network_bytes_per_sec{sent,recv}, uptime_seconds, agent_version, containers:[{name,image,status,health,cpu_percent,memory_mb}]}], warning?}` |
| `GET /admin/server/history?range=1h\|24h` | admin | chart series for CList's sparklines: `{generated, range, systems:[{name, points:[{t, cpu, mem, disk, load1, sent, recv}]}]}` — 1h uses Beszel's 1-minute records, 24h its 20-minute records; values may be null |
| `GET/PUT /admin/settings` | admin | clist-server-admin settings (see below) |

Errors from `/admin/server` and `/admin/server/history`: 401/403 (auth), 409 `not_configured` (Beszel creds
unset), 502 `beszel_unavailable` (hub down / login rejected); history also 400 `bad_range`. A 200 with
`systems: []` plus `warning` means the readonly user isn't on the system's user list.

## Auth
Same issuer-aware pattern as survey: kvstore Bearer token verified with
`clist_kvstore_auth.sync`, username must be in `ADMIN_USERNAMES` (compose env)
and issuer in the `ALLOWED_KVSTORE_URLS` setting. **Every data route is admin-only.**
Since clist-kvstore-auth 444bdd3 (2026-12-30), key fetches use the library's
safe fetcher: https only, public addresses only, no redirects, with size and
time limits. A JWT whose `iss` isn't a canonical public https origin is refused.

## Configuration — no .env
- Bootstrap values (`KVSTORE_URL`, `ADMIN_USERNAMES`, `DATA_DIR`) are plain
  `environment:` entries in `docker-compose.yml` — none are secrets.
- Settings (sqlite `app_settings` table in `/data/server_status.db`, volume
  `server_status_data`), set from CList Admin:
  - `BESZEL_URL` — default `http://beszel:8090` (private `beszel_internal` network)
  - `BESZEL_USER` — email of the Beszel `readonly` user
  - `BESZEL_PASSWORD` — sensitive (masked in GET, never sent to the browser)
  - `ALLOWED_KVSTORE_URLS`

## Beszel requirements
- The readonly Beszel user must be marked **Verified** in PocketBase admin
  (`/_/` → users → record → Verified → Save). Beszel's auth rule is
  `verified=true`; otherwise `/admin/server` returns 502 with "HTTP 403 for
  /api/collections/users/auth-with-password". Details: /srv/apps/beszel/CLAUDE.md.
- The readonly Beszel user must also be added to the monitored system's user list in
  the hub UI (or the hub run with `SHARE_ALL_SYSTEMS=true`) — Beszel's PocketBase
  rules only show systems whose `users` include the requester.
- Alerts/alerts_history are per-user in Beszel, so they are not visible to the
  readonly user; alerting is done by Beszel itself (Discord webhook).
- Beszel record shapes aren't a stable API; `beszel.py` reads every field with
  `.get()` so an upgrade degrades fields to null rather than erroring. Re-check
  field names in `beszel.py` after upgrading the Beszel image.

## Networks
`web` (Caddy → server_status:8087) and `beszel_internal` (server_status →
beszel:8090). Both external; `beszel_internal` is created by apps/beszel's compose,
so Beszel must be up first.

## Tests
No pytest in the image. Run in a throwaway container (doesn't touch the live one):
```
docker run --rm -v /srv/apps/server_status:/app:ro -w /app \
  -e PYTHONDONTWRITEBYTECODE=1 python:3.11-slim sh -c \
  "pip install -q -r requirements.txt pytest && python -m pytest -q -p no:cacheprovider tests"
```

## Data / backup
Only the settings DB lives in `server_status_data`. Losing it means re-entering
the Beszel readonly credentials — no monitoring history is stored here (that's
in Beszel's `beszel_data`).
