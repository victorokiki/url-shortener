# URL Shortener

A small, production-minded URL shortener built with **FastAPI** and **SQLite** (stdlib `sqlite3`).

- Short links with a random 7-character code or a custom alias
- Strict URL validation: only `http`/`https`; rejects `javascript:`, `data:`, `file:`, `vbscript:`, embedded credentials, whitespace/control characters and URLs over 2048 characters
- Redirects with **HTTP 307**, and `Cache-Control: no-store` so every visit is counted
- Click totals plus **per-day (UTC) stats**
- Optional expiry (`expires_in_days`); expired links return **410 Gone**
- **Rate limiting** on link creation (sliding window per client IP, `429` + `Retry-After`)
- A simple HTML page at `/` for creating links, and interactive API docs at `/docs`

## Quick start (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Then open <http://127.0.0.1:8000/> for the form or <http://127.0.0.1:8000/docs> for the API docs.

On macOS/Linux use `.venv/bin/python` instead of `.venv\Scripts\python`.

## API

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/links` | Create a link. Body: `{"url": str, "alias"?: str, "expires_in_days"?: int}`. `201` on success, `409` alias taken, `422` invalid input, `429` rate limited. |
| `GET` | `/{code}` | `307` redirect to the target. `404` unknown, `410` expired. |
| `GET` | `/api/links/{code}/stats` | Total clicks, per-day clicks, expiry state. |
| `GET` | `/healthz` | Liveness check. |
| `GET` | `/` | HTML form. |
| `GET` | `/docs` | OpenAPI / Swagger UI. |

Aliases are 3-32 characters (`A-Z a-z 0-9 - _`). Names the app uses itself (`api`, `docs`, `redoc`, `healthz`, ...) are reserved.

## Example session (real output)

Captured against a local server started with the command above (port 8765, temporary database):

```text
$ curl -s -X POST http://127.0.0.1:8765/api/links -H "Content-Type: application/json" \
       -d '{"url":"https://www.python.org/downloads/","alias":"py-dl","expires_in_days":7}'
{"code":"py-dl","short_url":"http://127.0.0.1:8765/py-dl","target_url":"https://www.python.org/downloads/","created_at":"2026-12-08T10:51:37.914465Z","expires_at":"2026-12-15T10:51:37.914465Z"}

$ curl -s -X POST http://127.0.0.1:8765/api/links -H "Content-Type: application/json" -d '{"url":"https://fastapi.tiangolo.com/"}'
{"code":"V2eUlNP","short_url":"http://127.0.0.1:8765/V2eUlNP","target_url":"https://fastapi.tiangolo.com/","created_at":"2026-12-08T10:51:37.955413Z","expires_at":null}

$ curl -s -i http://127.0.0.1:8765/py-dl
HTTP/1.1 307 Temporary Redirect
cache-control: no-store
location: https://www.python.org/downloads/

$ curl -s -X POST http://127.0.0.1:8765/api/links -H "Content-Type: application/json" -d '{"url":"javascript:alert(1)"}'
{"detail":[{"type":"value_error","loc":["body","url"],"msg":"Value error, Scheme 'javascript' is not allowed; use http or https.", ...}]}

$ curl -s -X POST ... -d '{"url":"https://example.com","alias":"py-dl"}'
{"detail":"Alias 'py-dl' is already taken."}          # HTTP 409

$ curl -s http://127.0.0.1:8765/api/links/py-dl/stats
{"code":"py-dl","target_url":"https://www.python.org/downloads/","created_at":"2026-12-08T10:51:37.914465Z","expires_at":"2026-12-15T10:51:37.914465Z","expired":false,"clicks":2,"daily":[{"day":"2026-12-08","clicks":2}]}

# More creates in the same minute (default limit 10/min; 3 create calls were already made above):
201 201 201 201 201 201 201 429 429
HTTP/1.1 429 Too Many Requests
retry-after: 55
```

(Some response headers trimmed for readability.)

The HTML form was also tried in a browser against the same server: submitting
`https://docs.python.org/3/library/sqlite3.html` with alias `sqlite-docs` displayed
`Short link: http://127.0.0.1:8765/sqlite-docs`.

## Configuration

All settings are environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `SHORTENER_DB` | `shortener.db` | SQLite file path |
| `SHORTENER_BASE_URL` | *(request origin)* | Public origin for `short_url`, e.g. `https://sho.rt` |
| `SHORTENER_RATE_LIMIT` | `10` | Creates allowed per client per window |
| `SHORTENER_RATE_WINDOW` | `60` | Window length in seconds |
| `SHORTENER_CODE_LENGTH` | `7` | Length of random codes |

## Tests

```text
$ .venv\Scripts\python -m pytest
.........................................................                [100%]
57 passed in 1.62s
```

The suite uses FastAPI's `TestClient` with a temporary database per test and an injected clock, covering:
create (random and custom), alias clash (409), invalid and reserved aliases, 15 kinds of invalid/unsafe URL,
307 redirects and click counting, 404/410, expiry boundaries, per-day stats across several days,
rate limiting and its window reset, the HTML page, `/docs`, and persistence across app restarts.

## Design notes

- `app/validation.py` and `app/ratelimit.py` have no FastAPI dependency, so they are unit-tested directly.
- `create_app()` is a factory: settings, the wall clock and the limiter clock are injected, which keeps tests fast and deterministic. Run it with `uvicorn --factory`.
- Each DB operation opens a short-lived connection, which is safe under FastAPI's thread pool. Click updates (total + daily upsert) run in one transaction.
- Random codes come from `secrets` (62^7, about 3.5 trillion combinations) and retry on the rare collision.

## Limitations

- The rate limiter is in memory, so limits are per process. With several workers, or behind a reverse proxy (where every request comes from the proxy IP), move limiting to the proxy or a shared store such as Redis, and read the client IP from a trusted `X-Forwarded-For`.
- No authentication: anyone who can reach the service can create links and read stats.
- SQLite suits a single host; switch to PostgreSQL for multi-host deployments.

## Licence

Code: MIT, see [LICENSE](LICENSE).
