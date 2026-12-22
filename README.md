# server_status

An admin-only JSON API that powers the **Server** view in [CList](https://clist.mooc.ca)'s
Admin panel. It reads a [Beszel](https://beszel.dev) monitoring hub over a private Docker
network, using a read-only Beszel account. It returns a compact summary of the host and its
containers, plus chart history.

The Beszel dashboard itself stays internal. CList talks only to server_status, which
checks that the caller is a CList administrator (a kvstore sign-in token whose username is
in `ADMIN_USERNAMES`) before it reads Beszel.

## Endpoints

| Route | Who | Returns |
|---|---|---|
| `GET /health` | anyone | `{"ok": true}`, nothing else |
| `GET /admin/server` | admins | current host and container summary |
| `GET /admin/server/history?range=1h\|24h` | admins | chart points (Beszel's 1-minute records for 1h, 20-minute records for 24h) |
| `GET`/`PUT /admin/settings` | admins | settings, with the password masked ([clist-server-admin](https://github.com/Downes/clist-server-admin)) |

Errors: 401/403 auth; 409 `not_configured`; 502 `beszel_unavailable`; 400 `bad_range`.
A 200 with an empty `systems` list and a `warning` means the read-only Beszel user hasn't
been added to the system in Beszel.

## Configuration (no `.env` file)

- `docker-compose.yml` `environment:` holds the non-secret values needed to start:
  `KVSTORE_URL` (your kvstore's public https address), `ADMIN_USERNAMES`, `DATA_DIR`.
  Change these for your own install.
- Settings entered from CList Admin → Server Status are stored in the service's own
  database: `BESZEL_URL` (default `http://beszel:8090`), `BESZEL_USER`, `BESZEL_PASSWORD`
  (a secret, never sent to the browser) and `ALLOWED_KVSTORE_URLS`.

The container joins the external `web` network (for the reverse proxy) and the
`beszel_internal` network (created by Beszel's compose file), so start Beszel first.

## Setup

The full walkthrough covers installing Beszel, creating the read-only user, the Caddy
configuration, connecting CList, and troubleshooting. It's in CList's
[docs/server-monitoring.md](https://github.com/Downes/CList/blob/main/docs/server-monitoring.md).

## Tests

```
docker run --rm -v "$PWD":/app:ro -w /app -e PYTHONDONTWRITEBYTECODE=1 python:3.11-slim \
  sh -c "pip install -q -r requirements.txt pytest && python -m pytest -q -p no:cacheprovider tests"
```

## Licence

MIT. See [LICENSE](LICENSE).
