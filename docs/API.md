# Venvy API Documentation

**Version:** v5.0.0
**Base URL:** `http://<host>:<port>/api` (default `http://127.0.0.1:54783`)
**Protocol:** REST over HTTP/1.1, JSON request/response bodies unless noted
**Auth:** Session cookie (server-issued), CSRF double-submit token

---

## 1. Overview

Venvy is a self-hosted "premium application manager" — a control plane for running, isolating, and exposing multiple applications (Python, Node.js, Bun, Deno, Go, Rust, PHP, Ruby, Java, static sites) from a single host. The API lets a client:

- Authenticate and manage user accounts (admin/operator/viewer roles)
- Upload, configure, start/stop/restart, and delete hosted apps
- Browse, edit, upload, and download app files in a sandboxed directory
- Manage each app's dependencies with its runtime's package manager (pip, npm, bun, deno, go, cargo, composer, bundler)
- Stream/tail app logs
- Inspect host-level metrics and take database backups
- Publish apps publicly through a Cloudflare Tunnel + DNS
- Open an interactive terminal into an app's environment (WebSocket)

All endpoints except `GET /api/health` and `GET /` live under `/api` and are subject to an optional IP allowlist, session authentication, and CSRF protection (see §2–3).

---

## 2. Authentication

### 2.1 Session model

Venvy uses **server-side sessions**. Every authenticated request needs **two** secrets:

| Secret | Where it lives | Purpose |
|---|---|---|
| `session` cookie | `HttpOnly`, `SameSite=Strict`, `Secure` when the request came over HTTPS (directly, or through the tunnel: `X-Forwarded-Proto: https` from a trusted proxy) or `SESSION_COOKIE_SECURE=1`, 30-day max-age | Identifies the session |
| `X-Venvy-Key` header | returned as `auth_key` by login/setup; the web UI keeps it in `localStorage` | Proves the request comes from the Venvy UI's own origin |
| `csrf_token` cookie | `SameSite=Lax`, **not** HttpOnly, `Secure` if configured | Double-submit CSRF token, auto-issued on first response |

Why the header: browsers send cookies to *every port* on a host, so the `session` cookie also reaches each hosted app opened at `http://<same-host>:<port>`. `localStorage` is per origin (port included) and never sent automatically, so a hosted app that captures the cookie still can't use it. A request with the cookie but no (or a wrong) key gets `401`.

Both secrets are stored only as SHA-256 hashes in `data.db`. A session is valid for 30 days from issuance and **slides forward** automatically: any authenticated request extends `expires_at` to a fresh 30 days if fewer than 7 days remain. Changing your password signs out all of your other sessions.

**Downloads.** A plain `<a download>` link can't send the header, so the client first calls `POST /api/auth/download-ticket` and appends the returned ticket as `?ticket=` to the download URL. Tickets are single-use, expire after 60 s, and only work together with the same user's session cookie.

### 2.2 First-run setup

The server has no users on first boot. `GET /api/auth/status` reports `user_exists: false` until the initial admin is created via `POST /api/auth/setup`. Only one account may be created this way — the endpoint returns `400` on every call thereafter.

Setup also needs a one-time **setup code**, so that whoever reaches a fresh install first can't claim it. While no user exists the server keeps it in `.setup-code` in the data directory (mode `0600`) and logs it at startup (`journalctl -u venvy`); `install.sh` prints it at the end of a fresh install. Dashes, spaces and case don't matter. The file is removed once the admin exists.

### 2.3 Login flow

```
1. Client → POST /api/auth/login { username, password }
2. If the account has TOTP enabled and no totp_code was sent → 403 "totp_required"
3. Client retries with totp_code included
4. Server sets the "session" cookie and returns { ok, username, role, auth_key }
5. Client sends auth_key as the X-Venvy-Key header on every later request
```

Failed logins are rate-limited per client IP — 5 failures lock that IP out for 5 minutes — and, independently, per username (20 failures from anywhere). Both answer `429` with `Retry-After` (and, for older clients, `X-Retry-After`). A successful login clears the counters. The username is compared after trimming surrounding whitespace, as it is when an account is created.

### 2.4 CSRF protection

Every mutating request (`POST`, `PUT`, `DELETE`, `PATCH` — anything but `GET`/`HEAD`/`OPTIONS`/`TRACE`) under `/api/` must echo the `csrf_token` cookie value back in an `X-CSRF-Token` header. Requests that omit or mismatch it receive `403 {"detail": "CSRF validation failed"}` before reaching the route handler. Clients should read the cookie (it's not `HttpOnly`) and attach it to every state-changing call.

### 2.5 Two-factor authentication (TOTP)

Standard RFC 6238 TOTP (SHA-1, 6 digits, 30-second step), compatible with any authenticator app. Setup is two steps: begin (issue a pending secret) → confirm (verify a code to activate it). Disabling requires re-entering the current password.

### 2.6 CORS

`CORSMiddleware` is configured with `allow_credentials=True` and `allow_origins` set from the `ALLOWED_ORIGINS` environment variable (comma-separated). **If unset, `allow_origins` is an empty list — the API accepts same-origin requests only.** A frontend served from a different origin (e.g. a separate dev server on another port, or a CDN-hosted SPA) will have every request blocked by the browser unless the operator sets `ALLOWED_ORIGINS` to include that origin. There's no wildcard fallback (`allow_credentials=True` makes `"*"` invalid under the CORS spec anyway).

### 2.7 IP allowlisting

If the server is started with the `IP_ALLOWLIST` environment variable set (comma-separated IPs), every `/api/*` request (and the terminal WebSocket) is checked against it. Requests from IPs off the list get `403`.

How the client IP is determined (also used by the login lockout and rate limits): the raw TCP peer address. `X-Forwarded-For` is never used (uvicorn runs with `proxy_headers=False`). `CF-Connecting-IP` is honoured **only** when the TCP peer is in `TRUSTED_PROXY_IPS` (default `127.0.0.1,::1`, i.e. `cloudflared` on the same host), because only then did the request really pass through Cloudflare. If `cloudflared` runs on a different machine, add that machine's IP to `TRUSTED_PROXY_IPS`.

An address alone can't tell `cloudflared` from other software on the same host: with the default setting, a hosted app can connect over loopback and send its own `CF-Connecting-IP`. To close that, set `VENVY_PROXY_SECRET` and add a Cloudflare request-header transform rule that sends the same value as `X-Venvy-Proxy-Secret`; the header is then only believed on requests that carry the secret (it is stripped from hosted apps' environments). Independently of this, failed logins are also limited per username (20 failures → 5-minute lock), so varying the apparent IP does not allow unlimited password guessing.

---

## 3. Roles & Permissions

Every user has exactly one role, checked on every request:

| Role | Can do |
|---|---|
| **admin** | Everything an operator can, plus: manage users, view/change system settings, view host metrics, create/list DB backups, test & configure Cloudflare credentials |
| **operator** | Full app lifecycle (create, start/stop/restart, edit config, delete), file management, package management, log management, tunnel publish/unpublish |
| **viewer** | Read-only — list permitted apps, view stats/metrics/logs/packages/tunnel mappings, and view basic system info. Cannot mutate anything, browse/download app files, read deploy logs/build commands/job commands, open terminals, or list host ports |

Apps, files, and settings belong to the **Venvy instance**, not to the individual user who created them — any authenticated user of sufficient role can act on any app.

Two FastAPI dependencies enforce this on every route:
- `check_admin` → 403 unless `role == "admin"`
- `require_operator` → 403 unless `role in ("admin", "operator")`

Unauthenticated requests always receive `401`.

---

## 4. Conventions

### 4.1 Request/response format
All bodies are `application/json` except file uploads (`multipart/form-data`) and file downloads (raw binary via `Content-Disposition`).

### 4.2 Standard error shape
```json
{ "detail": "Human-readable error message." }
```
Validation errors (`422`) use FastAPI's standard shape:
```json
{
  "detail": [
    { "loc": ["body", "field"], "msg": "field required", "type": "missing" }
  ]
}
```

### 4.3 HTTP status codes used

| Code | Meaning |
|---|---|
| `200` | Success |
| `400` | Bad request — invalid input, invalid state transition |
| `401` | Not authenticated / session invalid or expired |
| `403` | Authenticated but forbidden (role, CSRF, IP allowlist, path traversal) |
| `404` | Resource not found |
| `409` | Conflict (e.g. duplicate backup filename) |
| `413` | Payload too large — a request body over the limit for its path (see §4.4b), or an upload over its own limit |
| `422` | Request validation error |
| `429` | Rate limited |
| `500` | Internal error |
| `502` | Upstream (e.g. Cloudflare API) failure |

### 4.4 Rate limiting

Two independent limiters, both keyed by client IP:

| Limiter | Scope | Limit |
|---|---|---|
| Login | `POST /api/auth/login` | 5 failed attempts per client IP → 5-minute lockout; independently, 20 failed attempts for one username (from any IP) → 5-minute lockout of that username |
| Mutations | Every app/file/package/log/tunnel-mutating route except `POST /files/upload/chunk` (one large file is hundreds of chunks) | 600 requests / 60-second sliding window (the file manager sends one request per item) |
| Password prompts | `PUT /api/auth/password`, `POST /api/auth/totp/disable` | 5 wrong passwords for one account → 5-minute lockout of those two routes for that account |

All return `429` with a `Retry-After` header in seconds (`X-Retry-After` carries the same value for older clients).

### 4.4b Request size limits

A request body is refused with `413` before it is read when it is larger than its path allows: 17 MB for the chunked upload endpoints (`…/upload/chunk`, a 16 MB chunk plus its form fields), 400 MB for the single-request uploads (`POST /api/apps/upload`, `POST /api/apps/{id}/files/upload`), and 16 MB for everything else. Requests without a `Content-Length` are counted as they arrive and cut off at the same limit.

### 4.4a Background jobs

Operations that can run for minutes answer immediately with `{"job_id": "..."}` instead of blocking (Cloudflare cuts off proxied requests after 100 s): `POST /apps/upload`, `POST`/`DELETE /apps/{id}/packages`, `POST /system/backup`, `POST /system/backup/restore/{filename}`. Input validation still happens up front and fails the request itself with `4xx`.

#### `GET /api/jobs/{job_id}`
Any authenticated user; only the job's creator (or an admin) can see it. Finished jobs are kept for an hour.
```json
{ "id": "…", "kind": "package_install", "status": "running | done | error", "result": { }, "error": null, "code": null }
```
`result` is what the endpoint used to return directly; on `error`, `error` holds the message and `code` the HTTP status it corresponds to.

### 4.5 Path safety

All file-tree, file-op, download, and upload endpoints resolve the requested path against the app's sandbox root and reject anything that escapes it (`403`), as well as writes to files Venvy itself manages in the app root (`.jailrc*`, `.jailsh*`, `.bashrc-venvy*`).

---

## 5. Endpoint Reference

### 5.1 Auth — `/api/auth`

#### `GET /api/auth/status`
Unauthenticated. Reports instance/session state.
```json
{
  "user_exists": true,
  "authenticated": true,
  "username": "alice",
  "role": "admin",
  "totp_enabled": false
}
```

#### `POST /api/auth/setup`
One-time only — creates the first (admin) account and logs it in (response includes `auth_key`, see §2.1). `400` if any user already exists · `403` wrong or missing setup code (see §2.2; wrong codes count towards the login lockout, `429`).

**Body:** `{ "username": "string", "password": "string", "setup_code": "string" }`
**Password policy:** ≥ 8 characters, must contain at least one letter and one digit.

#### `POST /api/auth/login`
**Body:** `{ "username": "string", "password": "string", "totp_code"?: "string" }`
**Responses:** `200` sets session cookie and returns `{ ok, username, role, auth_key }` · `401` invalid credentials/code · `403 "totp_required"` when TOTP is enabled and no code was sent · `429` when rate-limited.

#### `POST /api/auth/logout`
Deletes the server-side session record and clears the cookie. Idempotent.

#### `PUT /api/auth/password`
Change the caller's own password.
**Body:** `{ "current_password", "password", "password_confirm" }`
**Errors:** `401` wrong current password · `400` mismatch or weak new password · `429` after 5 wrong passwords (§4.4).
On success every other session of this user is revoked; the calling session stays signed in.

#### `POST /api/auth/download-ticket`
Returns `{ "ticket": "..." }`: a one-time, 60-second ticket to append as `?ticket=` to `GET /files/download` or `GET /system/backups/{filename}/download` (see §2.1), or the app log download. A ticket is only good for apps its user may use.

#### `GET /api/auth/totp/setup`
Generates (or re-returns) a pending TOTP secret + `otpauth://` URI for QR display. **Does not enable TOTP.** `400` if TOTP is already enabled — disable it first (which requires the password) to enrol a new authenticator.
```json
{ "ok": true, "secret": "BASE32SECRET", "uri": "otpauth://totp/Venvy:alice?..." }
```

#### `POST /api/auth/totp/setup/confirm`
**Body:** `{ "totp_code": "123456" }`
Verifies the code against the pending secret; on success, enables TOTP for the account. `400` if no pending setup or the code is wrong.

TOTP codes are single-use: a code (at login or here) is rejected once it, or a later one, has been accepted. Secrets are stored encrypted.

#### `POST /api/auth/totp/disable`
**Body:** `{ "password": "string" }`
Disables TOTP after re-verifying the current password.

---

### 5.2 User Management — `/api/users` (admin only)

#### `GET /api/users`
Returns `[{ "id", "username", "role", "all_apps", "app_ids", "totp_enabled" }, ...]`.

#### `POST /api/users`
**Body:** `{ "username", "password", "role"? }` — role defaults to `operator`; must be one of `admin | operator | viewer`.
**Errors:** `400` username taken, invalid role, or weak password.

#### `PUT /api/users/{user_id}` (browser session)
**Body:** any of `{ "role", "password", "reset_totp": true }`. Changes another user's role (making them `admin` gives them every app), sets a new password for them (same strength rules as `POST`), or switches their two-factor authentication off (a lost authenticator). A new role or password signs that user out of every session. `400` for your own account (change it under `PUT /api/auth/password`), an invalid role or a weak password; `404` for an unknown user.

#### `DELETE /api/users/{user_id}`
Deletes the account and its active sessions. **Does not** touch or reassign any apps (apps belong to the instance). `400` if attempting to delete yourself.

---

### 5.3 Apps — `/api/apps`

#### `GET /api/apps`
Authenticated (any role). Returns every app on the instance as an array of the **App object** (§6.1), reconciling stale state first (an app marked `running` whose PID has died is flipped to `stopped`). Secrets (env vars, decrypted values) are included only for `admin`/`operator` roles; `viewer` gets a redacted view — see §6.1.

#### `POST /api/apps/upload`
`require_operator`. `multipart/form-data`.

| Field | Type | Notes |
|---|---|---|
| `name` | string | required |
| `runtime` | string | default `python`; one of the `key`s of `GET /api/runtimes` (`python`, `node`, `bun`, `deno`, `rust`, `go`, `php`, `ruby`, `java`, `static`). Rejected with `400` when the host lacks the runtime's tools. How `entrypoint` is read depends on the runtime — see §5.3a |
| `entrypoint` | string | default `""` |
| `start_on_boot` | bool | default `false` |
| `restart_policy` | string | `never` \| `on-failure` \| `always` |
| `files` | file[] | optional app source files (50 MB each). The web UI sends none here and uploads them afterwards via `POST /files/upload/chunk` |
| `requirements` | file | optional `requirements.txt` / `Cargo.toml`. For the other runtimes, a manifest (`package.json`, `go.mod`, `Gemfile`, `composer.json`) uploaded among `files` is installed while the app is `installing`; one that arrives later is installed on the first start |
| `git_url` | string | optional repository (`https://…`, `ssh://…` or `user@host:path`), checked before anything is created (`400` if refused). The app's first deploy (`POST /apps/{id}/deploy`, with `{"start": true}` to start it too) fetches the code; for an ssh repository, make a deploy key first (`POST /apps/{id}/git/key`) |
| `git_branch` | string | default `main` |
| `git_token` | string | optional access token for a private `https://` repository; stored encrypted |

Creates the app's directory and DB record right away (status `installing`), then builds the virtual environment and installs `requirements.txt` in a **background job** (§4.4a; 10-minute pip timeout). Response: `{ "job_id", "app_id", "skipped_files": [{ path, reason }] }`. The job's `result` is the full **App object** (§6.1) with status `stopped`. If the job fails, the app, its directory and (with per-app users) its OS user are removed again. Starting or deleting an app while it is `installing` answers `409`.

#### `PUT /api/apps/{app_id}`
`require_operator`. Partial update — any field omitted (or `null`) is left unchanged.
```json
{
  "name": "string",
  "start_on_boot": true,
  "restart_policy": "on-failure",
  "runtime": "python",
  "port": 8001,
  "manual_ports": [8001, 8002],
  "env_vars": { "KEY": "value" },
  "entrypoint": "main.py",
  "url_source_pref": "local",
  "memory_limit_mb": 512,
  "cpu_limit_percent": 50,
  "healthcheck_path": "/health",
  "health_interval": 30,
  "health_failures": 3,
  "health_restart": true,
  "domain": "app.example.com",
  "disk_limit_mb": 2048
}
```
`healthcheck_path` is a path on the app (`""` switches the check off); `health_interval` 5–3600 s; `health_failures` 1–20. `domain` is a hostname (`""` removes it; `409` if another app has it) — see §5.12. `disk_limit_mb` (`0` removes it) is a soft limit that raises an alert. `env_vars` changes are noted in the app's environment history (names only).

#### `DELETE /api/apps/{app_id}`
`require_operator`. Stops the process if running, closes terminals open on the app, removes its published tunnel routes and DNS records, and deletes its files, venv, and DB record. Starting the app is held off until the delete has finished.
```json
{ "ok": true, "warnings": [] }
```
`warnings` is a list of sentences for the user about anything outside Venvy that could not be cleaned up — in practice a hostname that Cloudflare could not be told to drop and that therefore still points at this server. The app itself is deleted either way.

#### `POST /api/apps/{app_id}/control?action={start|stop|restart}`
`require_operator`, rate-limited. Queues the lifecycle transition **asynchronously** and returns immediately with the intermediate status:
```json
{ "status": "starting", "queued": true }
```
Poll `GET /api/apps` (or `.../stats`) to observe the final `running` / `stopped` / `error` state. `400` for any action other than `start`, `stop`, or `restart`.

#### `GET /api/apps/{app_id}/stats`
Any authenticated role. Process stats from the background metrics collector (a sample at most a few seconds old, including the app's child processes); all zeros when the app is not running.
```json
{ "cpu": 3.2, "memory": 84.5, "uptime": 1523.7 }
```
`cpu` is percent (`psutil` instantaneous sample — expect noisy/`0.0` values unless you poll it more than once, since the first call after process start has no prior sample to diff against). `memory` is RSS in **MB**. `uptime` is seconds since `last_start_time`. If the app has no `pid` or `psutil` isn't installed, all three fields are `0`/`0.0` — this is not an error.

---

### 5.3a Runtimes — `GET /api/runtimes`

Any role. The runtimes this Venvy can host, and whether this host has what each needs:

```json
[{ "key": "node", "label": "Node.js (npm)", "installed": true, "packages_installed": true,
   "install_hint": "sudo apt-get install -y nodejs npm …",
   "entry": "optional", "entry_default": "", "entry_label": "Entrypoint File",
   "entry_placeholder": "server.js (blank = npm start)", "entry_help": "…",
   "packages": "manage", "pkg_help": "", "pkg_example": "Package name, e.g. express@4", "can_sync": true }, …]
```

`entry` says how `entrypoint` behaves: `required` (must be set before the app can start), `optional` (blank has a meaning, e.g. `npm start`) or `fixed` (always `entry_default`, any value sent is replaced). `packages` is `manage` (list, install, remove), `list` (read-only) or `none`.

| Runtime | Starts with |
|---|---|
| `python` | `<venv>/bin/python <entrypoint>` |
| `node` | `node <entrypoint>`; `npm start` if blank |
| `bun` | `bun run ./<entrypoint>`; `bun run start` if blank |
| `deno` | `deno run --allow-all <entrypoint>`; `deno task start` if blank |
| `rust` | `cargo run` |
| `go` | `go run .` (needs a `go.mod`) |
| `php` | `php -S 0.0.0.0:<port>` on the app folder (or `public/`), with the entrypoint as router script or Venvy's own router if blank |
| `ruby` | `ruby <entrypoint>`, or `rackup` for a `.ru` file; both under `bundle exec` when there is a `Gemfile` |
| `java` | `java -jar <entrypoint>`; `PORT` and `SERVER_PORT` carry the port |
| `static` | Venvy's static file server on the folder named by `entrypoint` (blank: `public`, `dist`, `build`, `site`, `www` or `html`, else the app folder) |

`php` and `static` name the port on the command line, so an app without a port gets a free one assigned at start. If an app's dependencies were never installed (`node_modules`, `vendor`, `vendor/bundle` missing next to a manifest) the first start installs them, with the output in the app's log.

---

### 5.4 Files — `/api/apps/{app_id}/files`

All paths are relative to the app's sandbox root and validated to prevent traversal outside it.

#### `GET /files/tree?path=`
`require_operator`. Lists immediate children of `path` (default: app root). Dotfiles (e.g. `.env`) are listed; internal directories (`venv`, `__pycache__`, `logs`, `node_modules`, `.git`, etc.) and Venvy's own `.jailrc*`/`.jailsh*`/`.bashrc-venvy*` files are omitted. Sorted directories-first, then alphabetically. Viewers don't get file contents — app directories routinely hold `.env`/config files with real secrets, so this is gated the same as `files/op` rather than left on bare authentication. With `hashes=true` each file also has `sha256` (`null` for a link or a file over 256 MB), for clients that sync files and must not take a same-size edit for an unchanged file.
```json
[{ "name": "main.py", "path": "main.py", "is_dir": false, "size": 1240 }]
```

#### `POST /files/op`
`require_operator`, rate-limited.
**Body:** `{ "operation", "path", "new_path"?, "content"? }`

Paths are resolved once and then opened without following symlinks. `delete`, `rename` and `copy` act on a symlink itself, not on what it points to; copying a folder copies links as links. A path that leads outside the app directory answers `403`; a missing `rename`/`copy` source answers `404`; an existing destination answers `409`.

| Operation | Required fields | Behavior |
|---|---|---|
| `create_file` | `path` | Creates parent dirs + an empty file |
| `create_folder` | `path` | Creates directory (and parents) |
| `delete` | `path` | Recursively deletes file or directory |
| `rename` | `path`, `new_path` | Moves the file/dir; `409` if `new_path` already exists |
| `copy` | `path`, `new_path` | Copies file (with metadata) or directory tree; `409` if `new_path` already exists |
| `save` | `path`, `content` | Overwrites file content (UTF-8) atomically (temp file + rename), keeping the file mode |

Writes to `.jailrc*` / `.jailsh*` / `.bashrc-venvy*` are rejected with `403` regardless of role. Every operation except `create_folder` refuses the app root itself (`path: ""`) with `400`, so e.g. `delete` can't wipe the whole app. With per-app users (§7), files Venvy creates are handed to the app's user.

#### `GET /files/download?path=`
`require_operator`. Streams the file as an attachment with cache-busting headers. `404` if the path isn't a regular file.

#### `POST /files/upload`
`require_operator`, rate-limited. `multipart/form-data`: `path` (target dir, default root) + `files[]`.
Single-request upload, kept for API clients (the web UI uses the chunked endpoint below). Files stream to disk, 50 MB per file.
- Each file's name may contain folders (`sub/dir/file.txt`). Rejected: absolute paths, `.`/`..`/empty segments, backslashes, control characters, segments over 255 bytes, and Venvy's reserved filenames.
- A rejected or oversized file doesn't fail the request. It is left out and listed: `{ "ok": true, "skipped": [{ "path", "reason" }] }`.

#### `POST /files/upload/chunk`
`require_operator`, **not** mutation-rate-limited. `multipart/form-data`, one chunk of one file per request:

| Field | Notes |
|---|---|
| `upload_id` | 32 lowercase hex chars, client-generated, one per file |
| `path` | target directory (default root) |
| `rel_path` | file path relative to `path`; same rules as `/files/upload` (`400` otherwise) |
| `offset` | byte offset of this chunk; must equal the bytes received so far |
| `total` | final file size in bytes |
| `chunk` | the bytes (≤ 16 MB) |

Chunks are appended to `DATA_DIR/.upload-tmp/`. Once `total` bytes are in, the file is moved into place atomically. Response: `{ "ok": true, "received": <bytes>, "done": <bool> }`.
- `409 {"detail": {"message", "received"}}`: offset mismatch (e.g. the previous response was lost). Resume from `received`.
- `413`: `total` is over the limit (`VENVY_MAX_UPLOAD_MB`, default 10240). `507`: not enough free disk space (checked on the first chunk).
- `409` with a string detail: the destination already exists as a folder.
- Partial files untouched for 24 h are purged automatically.

#### `DELETE /files/upload/{upload_id}`
`require_operator`. Discards a partial upload (e.g. after the user cancels).

---

### 5.5 Packages — `/api/apps/{app_id}/packages`

Each runtime uses its own package manager: `pip` in the app's venv, `cargo`, `npm`, `bun`, `deno`, `go`, `composer`, `bundle`. Runtimes without one (`java`, `static`) list `[]` and answer `400` to install and remove.

#### `GET /api/apps/{app_id}/packages`
Any role. Response shape **differs by runtime**:
- **Python:** raw output of `pip list --format=json` — `[{ "name": "requests", "version": "2.31.0" }, ...]`.
- **Rust:** parsed from `Cargo.toml`'s `[dependencies]` + `[dev-dependencies]` — `[{ "name": "serde", "version": "1.0" }, ...]` (version string as written in the manifest, e.g. `"1.0"` or `"unknown"` if it's a table without a `version` key).
- **Node.js, Bun:** `package.json`'s `dependencies` + `devDependencies`. **Deno:** the `imports` of `deno.json`/`deno.jsonc` (and `package.json`). **Go:** the direct `require`s of `go.mod`. **PHP:** `composer.json`'s `require` + `require-dev` (without `php` and `ext-*`). **Ruby:** the gems named in the `Gemfile`, with the version from `Gemfile.lock` when locked. All as `[{ "name": "express", "version": "^4.19.0" }, ...]` — the range as written in the manifest.
- On any internal failure (missing venv, unparsable manifest, subprocess timeout) this endpoint returns `[]` rather than an error — a frontend should treat an empty array as "possibly failed, not necessarily zero packages" and not surface it as a hard error state.

#### `POST /api/apps/{app_id}/packages`
`require_operator`, rate-limited. **Body:** `{ "name": "package[extra]==1.2.3" }` (`crate@version` for Rust; `name`, `@scope/name` or `name@version` for Node.js and Bun; `jsr:@std/path` or `npm:express@4` for Deno; `module/path@version` for Go; `vendor/package:^1.0` for PHP; `gem` or `gem@version` for Ruby).
Package specifiers are validated against a strict allow-list regex (and may not start with `-`, so they can't be read as a pip/cargo option) before being passed to `pip install` / `cargo add` / `npm install --prefix <app dir>` / `bun add` / `deno add` / `go get` / `composer require` / `bundle add` (no shell is invoked). Runs as a **background job** (§4.4a); timeout 600 s (pip, npm) / 300 s (cargo).

#### `DELETE /api/apps/{app_id}/packages/{name}`
(`name` may contain slashes — `@scope/pkg`, `vendor/package`, Go module paths — percent-encoded or not.)
`require_operator`, rate-limited. Uninstalls via `pip uninstall -y` / `cargo remove` / `npm uninstall` / `bun remove` / `deno remove` / `go mod edit -droprequire` + `go mod tidy` / `composer remove` / `bundle remove` as a **background job** (§4.4a). Timeout: 300 s (Python, Node.js) / 120 s (Rust).

#### `POST /api/apps/{app_id}/packages/sync`
`require_operator`, rate-limited. Installs everything the app's manifest lists (`npm install`, `bun install`, `deno install`, `go mod download`, `composer install --no-dev`, `bundle install`) as a **background job** (§4.4a). `400` for runtimes without a manifest or an app that has none yet.

#### `GET /api/apps/{app_id}/scan-imports`
`require_operator` (it reads the app's source). Python-only static analysis: walks the app's `.py` files via `ast`, collects top-level imports, and diffs them against stdlib + the venv's installed packages + the app's own top-level modules. `venv`, `node_modules`, `.git` and similar directories are not searched; at most 5000 files of up to 2 MB each are read.
```json
{ "missing": ["requests", "numpy"], "installed_count": 24 }
```

---

### 5.6 Logs — `/api/apps/{app_id}/logs`

#### `GET /logs?lines=2000`
Any role. `lines` is clamped `1–10000` (default 2000). Reads at most the last 512 KB of the log file for performance, then returns the requested tail.
```json
{ "content": "...", "truncated": true, "total_lines": 5400 }
```

#### `DELETE /logs`
`require_operator`, rate-limited. Truncates the app's log file to empty.

Logs rotate while the app runs once `app.log` passes `VENVY_LOG_MAX_MB` (default 20); the newest 5 rotated files are kept. Lines longer than 64 KB are split. With per-app users (§7) logs live in `DATA_DIR/app-logs/<app_id>/` instead of the app directory.

---

### 5.7 System — `/api/system`

#### `GET /api/system/metrics` — admin only
Host-level CPU/memory/disk/load averages via `psutil` (returns `{"error": "psutil not installed"}` if the optional dependency is absent). `disk` describes the filesystem that holds Venvy's data directory.

#### `POST /api/system/backup` — admin only
Creates a **full** backup: a consistent `data.db` snapshot (via `VACUUM INTO`, safe on a live WAL-mode database), the `.venvy_key` encryption key, the entire `apps/` directory (code, venvs, logs), every app's `$APP_DATA_DIR` (`app-state/`, without caches) and the shared volumes (`volumes/`), bundled into one `full-YYYYMMDD-HHMMSS.tar.gz` in `backups/`. This is the only kind of backup created from here on — one file is enough to fully restore Venvy, so backing up never requires shell/filesystem access to the server.
Runs as a **background job** (§4.4a); the job's `result` is:
```json
{ "ok": true, "path": "/.../backups/full-20260802-143000.tar.gz", "size_bytes": 104857600 }
```
`409` if a backup or restore is already running — one runs at a time. Fails with `507` if free disk space looks insufficient. Only the newest `VENVY_BACKUP_KEEP` (default 10) full backups are kept; older ones are deleted after each new backup. Backups made by the schedule (`/api/system/backup/schedule`, §5.14) don't count towards that: the schedule keeps its own `keep` of them. `409` if a backup with the same second-resolution timestamp already exists (hard-linked into place atomically, so a losing concurrent request can never delete a winning one's file — see the source comment on `_create_full_backup_archive`). `500` on failure (disk full, tar error, etc).

#### `GET /api/system/backup/status` — admin only
What the running backup or restore is doing, or how the last one ended. The status belongs to the server, not to the request or job that started it: any admin session can read it, it is still there after the browser that started the operation is closed, and it survives the restart at the end of a restore.
```json
{ "operation": {
    "id": "9f2c41d07a3be615", "kind": "backup", "status": "running",
    "steps": ["Measuring apps and database", "Snapshotting the database", "Archiving app files", "Saving the backup"],
    "step": 2, "detail": "My App — 412.0 MB of 1.1 GB", "percent": 36,
    "started_at": "2026-08-02T14:30:00+00:00", "finished_at": null, "elapsed_sec": 41,
    "started_by": "admin", "filename": null, "size_bytes": null, "error": null } }
```
`operation` is `null` if none has ever run. `kind` is `backup` or `restore`; `status` is `running`, `done` or `error` (then `error` holds the message). `step` indexes `steps`; `percent` is the progress of that step, or `null` when it can't be measured. `filename` is the finished archive for a backup (with `size_bytes`) and the archive being restored for a restore. A restore's steps are: backing up the current state, unpacking and checking the archive, stopping apps, replacing apps/database/key, restarting Venvy — it stays `running` on the last step until the restarted process is up, which then reports `done`. An operation cut short by Venvy stopping is reported as `error` after the next start.

#### `POST /api/system/backups/upload/chunk` — admin only
Uploads a backup file that is not on this server (the usual case — backups are kept elsewhere) so it can be restored. `multipart/form-data`, one chunk per request, same protocol as `POST /apps/{id}/files/upload/chunk`: `upload_id` (32 hex chars, chosen by the client), `filename` (the file's name), `offset`, `total`, `chunk` (≤ 16 MB). Answers `{ "ok": true, "received": n, "done": false }`; `409` with `detail.received` if `offset` is not what the server has. `507` if the disk has no room for `total`. The last chunk answers `{ "done": true, "filename": "full-….tar.gz", "size_bytes": n }` after checking that the file is a gzip'd tar containing `data.db` (`400` and the upload is discarded if not). The backup keeps its `full-YYYYMMDD-HHMMSS.tar.gz` name if that name is free, otherwise it gets one from the current time. Nothing is restored by uploading: the file joins the list, and `POST /system/backup/restore/{filename}` restores it.

#### `DELETE /api/system/backups/upload/{upload_id}` — admin only
Discards the partial file of a cancelled upload. Abandoned partial uploads are removed after 24 hours.

#### `GET /api/system/backups` — admin only
Lists existing backups: `[{ "filename", "size_bytes", "created_at", "type" }, ...]`. `type` is `"full"` (the current format — restorable) or `"database"` (a legacy DB-only snapshot from an older Venvy version, kept listed so upgrading doesn't orphan it, but download/delete only — not restorable).

#### `GET /api/system/backups/{filename}/download` — admin only
Downloads a backup of either type. `filename` must match one of the fixed naming schemes (`full-YYYYMMDD-HHMMSS.tar.gz` or the legacy `data-YYYYMMDD-HHMMSS.db`); anything else is `400`, a non-existent file is `404`.

#### `DELETE /api/system/backups/{filename}` — admin only
Permanently deletes a backup of either type. Same filename validation as the download endpoint.

#### `POST /api/system/backup/restore/{filename}` — admin only
Rolls this **live** server back to a full backup — one made here or one uploaded. `409` if a backup or restore is already running; while one runs, `start`/`restart` of apps also answer `409`. The archive is unpacked and checked before anything is stopped, so an unreadable backup fails without touching the running instance. Only `type: "full"` backups are accepted (`400` for a legacy DB-only filename or anything not matching the naming scheme). **Body:** `{ "confirm": "RESTORE" }` — any other value is a `400` no-op, nothing is touched.

Sequence: (1) creates a fresh full backup of the *current* state first, so the restore itself can be undone if it turns out to be a mistake — if this safety backup fails, the request aborts here and nothing else is touched; (2) stops every running app; (3) extracts the target archive to a staging directory, rejecting any entry whose path would land outside it — including writes through symlinks extracted earlier (symlinks themselves are allowed: every venv has one to the system Python); (4) moves `app-state/`, `volumes/` and `apps/` aside and the backup's into their place, loads the backup's database into the live `data.db` through SQLite's backup API, and puts `.venvy_key` in place — if any of that fails, every folder moved aside goes back and nothing is changed (a restore cut off by a crash between two renames is put right at the next start); (5) restarts the whole Venvy process (`os.execv` — same PID, fresh process image) so every piece of in-memory state (DB connections, the encryption-key cache, active-process tracking, background tasks) reinitializes cleanly against the restored files.

Steps 1–5 run as a **background job** (§4.4a); its `result` is `{ "ok": true, "restarting": true }`. The process restarts ~3 s after the job reports `done`, so a polling client sees the result before the connection drops. Progress through the steps, and the outcome after the restart, are at `GET /system/backup/status`. Sessions are part of the database: after restoring a backup from another server, or one older than your login, you have to sign in again. Apps that were running are stopped and stay stopped — start them again manually after reconnecting.

#### `GET /api/system/info`
Any role. Returns the server's LAN IPv4 address: `{ "ipv4": "192.168.1.20" }`.

#### `GET /api/system/ports`
`require_operator`. Every TCP port something on the host is listening on, and up to 12 free ones in common ranges (3000–3009, 4000–4009, 5000–5009, 8000–8019, 8080–8089, 8888–8897, 9000–9009, 9090–9099) to suggest for a new app.
```json
{
  "listening": [
    { "port": 22, "pid": null, "app_name": null },
    { "port": 8001, "pid": 4242, "app_name": "My App" }
  ],
  "free": [3000, 3001, 3002, 4000, 4001, 4002, 5000, 5001, 5002, 8000, 8002, 8003]
}
```
`listening` is sorted by port, one entry per port. `pid` is the listening process when psutil can tell (often `null` for processes of other users); `app_name` is the app whose `port` it is, among the apps the caller has access to, else `null`.

#### `GET /api/system/settings/{key}` / `PUT /api/system/settings/{key}` — admin only
Generic key-value store for instance settings. Keys prefixed `cf_` (Cloudflare credentials) are transparently encrypted at rest with a local Fernet key (`.venvy_key`).
Secrets are write-only: `GET` for `cf_api_token` answers `{ "key", "value": "", "is_set": true|false }` and never the stored value. Other keys (including `cf_account_id` / `cf_tunnel_id`) are returned decrypted. Keys Venvy keeps its own state under (`global_env`, `backup_remote`, `venvy_hosts`, `totp_pending_*`) answer `400` to `PUT`.
**PUT body:** `{ "value": "string" }`

#### `POST /api/system/settings/batch` — admin only
**Body:** `[{ "key", "value" }, ...]` — saves multiple settings in one DB transaction. The same encryption rule applies per item.

#### `GET /api/system/cloudflare/status`
`require_operator`. Whether the Cloudflare integration is configured, without exposing the token: `{ "configured": true, "token_set": true, "account_id_hint": "0123abcd", "tunnel_id_hint": "89ef4567" }` (hints are the first 8 characters).

---

### 5.8 Cloudflare Tunnel — `/api/system/cloudflare`, `/api/apps/{app_id}/tunnel`

Lets an operator/admin expose a locally-running app on a public hostname through an existing Cloudflare Tunnel, updating both the tunnel's ingress rules and the zone's DNS.

#### `POST /api/system/cloudflare/test` — admin only
Verifies the saved `cf_api_token` / `cf_account_id` / `cf_tunnel_id` credentials and required permissions against the Cloudflare API.

#### `GET /api/system/cloudflare/zones` — `require_operator`
Lists active zones (domains) available on the configured Cloudflare account.

#### `GET /api/apps/{app_id}/tunnel`
Any role. Lists the app's current Cloudflare route mappings (hostname ↔ local port).

#### `GET /api/apps/{app_id}/tunnel/check?hostname=&local_port=`
`require_operator`. Pre-flight check before publishing: `{ "conflict": false }`, or `{ "conflict": true, "conflict_type": "local" | "remote" | "venvy", "reason", "owned_by", "blocked"? }`. `local`: another app has published the hostname (publishing moves it here); `remote`: the tunnel already sends it somewhere else (publishing overwrites it). With `"blocked": true` publishing would be refused (see below), so there is nothing to overwrite.

#### `POST /api/apps/{app_id}/tunnel/publish`
`require_operator`, rate-limited. **Body:** `{ "hostname": "app.example.com", "local_port": 8001 }`
Updates the Cloudflare Tunnel's ingress config and upserts a DNS `CNAME` record; releases the hostname from any other app that previously held it. Sets the app's `external_url`.
Refused: a `local_port` that is not one of the app's ports (`port`, `manual_ports`, the ports it listens on) — `400`; Venvy's own port — `400`; a port that is also another app's, or that something other than this app is listening on — `409`; a hostname Venvy itself has been signed in to under, or one the tunnel sends to Venvy's port — `409`; a hostname published by an app the caller has no access to — `403`; a hostname already in the tunnel that no Venvy app published, unless the caller is an admin — `403`.
```json
{ "ok": true, "hostname": "app.example.com", "url": "https://app.example.com", "dns_record_id": "..." }
```

#### `DELETE /api/apps/{app_id}/tunnel/publish?local_port=`
`require_operator`, rate-limited. Removes the ingress rule and the DNS `CNAME`. Clears `external_url` if no other route remains active for the app. `400` if no published route exists for that port.

---

### 5.9 Terminal — WebSocket

#### `WS /api/apps/{app_id}/terminal`
Checks, in order: the IP allowlist (§2.7); that the handshake's `Origin` matches the `Host` (or is in `ALLOWED_ORIGINS`) — WebSockets aren't covered by CORS, and pages on other ports of the same host (hosted apps) count as same-site; then authentication, from the `session` cookie plus a **first text frame** of `"\x01" + auth_key` (browsers can't set headers on a WebSocket handshake), which must arrive within 10 s. The shell inherits no file descriptors from Venvy beyond its PTY, and with per-app users (§7) it runs as the app's user. Subject to the IP allowlist (§2.7) — checked explicitly and first, since this route is registered directly on the app rather than on `api_router` and so doesn't pick up its `check_ip_allowlist` dependency automatically. Requires `operator` or `admin` role. Opens an interactive PTY (`bash --rcfile`, with the app's venv on `PATH` and the shared environment variables plus the app's own decrypted ones injected) inside the app's sandboxed directory. Closes with code `1008` and a `reason` string if: IP not allowlisted, unauthenticated, session invalid/expired, user not found, app not found, or role is `viewer`; with `1013` when `VENVY_MAX_TERMINALS` (default 64) terminals are already open. An open terminal is closed by the server when its app is deleted, when the user signs out or loses the role, and before a restore replaces the app files.

**Wire protocol** — all frames are **text frames**, not binary:

| Direction | Frame content | Meaning |
|---|---|---|
| Server → client | Raw UTF-8 text | Terminal output (stdout/stderr of the PTY), sent as-is — the client should feed it straight into a terminal emulator (e.g. xterm.js) which handles ANSI escape codes itself. No framing/wrapping. |
| Client → server | Raw UTF-8 text | Keystrokes / stdin, written directly to the PTY. |
| Client → server | `"\x00" + JSON` | **Control message**, distinguished by a leading NUL byte. Currently only resize is supported: `\x00{"cols": 120, "rows": 40}`. Max control-frame size is 4096 bytes; malformed JSON is silently ignored. |

There is no message-type envelope for normal I/O — a frontend must special-case any outgoing frame that would start with `\x00` (it won't happen from real keystrokes) and use that solely for resize events, typically sent on terminal-emulator `onResize` and once immediately after connecting to establish the initial size (default PTY size is 220×50 if never sent). The server does not send an initial "connected" message — the socket opening (readyState `OPEN`) is the only success signal; a close event with code `1008` before that is the failure signal.

On disconnect, the server sends `SIGHUP` to the shell, waits up to ~3s, then `SIGKILL`s it — no explicit "process exited" message is sent to the client.

---

### 5.10 Unauthenticated / meta

#### `GET /api/health`
No auth, no IP allowlist, no CSRF — intended for uptime monitors and Cloudflare active health checks that must be reachable even when misconfigured. Performs a real database round-trip so a corrupted/wedged DB reports unhealthy rather than a false positive.
```json
{ "ok": true, "status": "healthy", "uptime_seconds": 41213 }
```
Returns `503` with `"status": "degraded"` if the DB probe fails.

#### `GET /`
Serves the single-page application shell (`index.html`).

---

### 5.11 Deploying — `/api/apps/{app_id}/deploy`, `/git`, `/releases`

Everything that touches the app's files (git, the build command, tar) runs as the app's own user.

#### `GET /api/apps/{app_id}/deploy`
Any role with access to the app. `git` (repository, branch, `has_token`, `build_command`, `auto_deploy`, `public_key`, `webhook_path`, and — for operators and admins signed in through a browser, never through an API token — `webhook_secret`; a viewer gets `build_command` empty, like a job's command), `state` (`running`, `status`, `log` — the last lines of the current or last deploy, with the values of the app's and the shared environment variables of 6 characters or more replaced by `***`, redacted to `[]` for viewers, `started`, `finished`, `trigger`), `last` (`at`, `status`, `commit`) and `releases`.

#### `PUT /api/apps/{app_id}/git`
`require_operator`. `{ "git_url", "git_branch", "build_command", "auto_deploy", "token" }` — all optional. `git_url` is `https://…`, `ssh://…` or `user@host:path`; credentials in the URL, `ext::`/`file:` and anything with spaces or shell characters are refused (local paths only with `VENVY_ALLOW_LOCAL_GIT=1`). `token` (https only; `""` removes it) is stored encrypted and only ever sent to the repository's own host: changing `git_url` to another host without sending a new `token` removes the stored one. Turning `auto_deploy` on creates the webhook secret. Answers like `git` in `GET …/deploy` (`webhook_secret` not to an API token).

#### `POST /api/apps/{app_id}/git/key`
`require_operator`. Generates an SSH deploy key for the app (replacing any earlier one) and returns `{ "public_key" }`, to be added at the git host as a read-only deploy key.

#### `POST /api/apps/{app_id}/git/webhook-secret`
`require_operator`. New webhook secret; returns `{ "webhook_secret" }`.

#### `POST /api/apps/{app_id}/deploy`
`require_operator`, rate-limited. Body `{ "start": false }`. Starts a deploy and answers at once; follow `state` in `GET …/deploy`. `409` while one runs. A deploy: records what is there now (a git commit, or a snapshot of the files), fetches and checks out the branch (`git checkout -f -B`), installs the manifest's dependencies, runs the build command (`sh -c`, 30 min limit, with the app's environment), restarts the app if it was running (or `start: true`), then waits for it to answer (`VENVY_HEALTH_WAIT_SEC`, 60 s, or the health check's start period + 30 s): its health check passes; without one, the port it listens on (its process tree's, or what a docker / compose app's containers publish) answers with anything but HTTP 502, 503 or 504 (or, for a TCP service that isn't HTTP, accepts and keeps the connection). A process that listens on no port 6 s after the start (a worker) only has to keep running; a container app whose containers are up and publish nothing likewise. So does an app whose `health_type` is `none`. If anything fails the previous version is put back: `state.status` is `failed` (nothing was restarted) or `rolled-back` (it did not come up). The first deploy from a repository also snapshots the files that were there before (uploaded ones, say), and a failure puts them back and removes the new checkout. `409` while the app is being set up or a restore runs. Notifies `deploy_ok`, `deploy_failed` or `deploy_rolled_back`.

#### `GET /api/apps/{app_id}/releases` · `POST /api/apps/{app_id}/releases`
List (newest first; `kind` is `deploy`, `before-deploy` or `manual`; the last 10 are kept unless the app's `keep_releases` says otherwise; only what can be gone back to is recorded — a git commit or a snapshot) / take a manual one (a snapshot job for apps without git). Snapshots are tar archives of the app's files without `venv`, `node_modules`, `target`, `vendor/bundle`, `logs` and `.git`.

#### `DELETE /api/apps/{app_id}/releases/{release_id}`
`require_operator`, rate-limited. Deletes a release and its snapshot file; the running app is not touched. `404` for a release that does not exist or belongs to another app, `409` while a deploy runs.

#### `PUT /api/apps/{app_id}/git` — `keep_releases`
An integer from 1 to 50 (default 10, or `VENVY_KEEP_RELEASES`): how many releases the app keeps. Older ones, and their snapshot files, are deleted as soon as a new release is recorded — and at once when this is lowered (while a deploy or rollback runs, when it finishes). A release a rollback is restoring is never pruned before it is restored. `GET …/deploy` shows it in `git.keep_releases`.

#### `POST /api/apps/{app_id}/releases/{release_id}/rollback`
`require_operator`. Restores a release — a git commit, or a snapshot (which overwrites files; it deletes nothing, so files added since the snapshot stay) — then installs dependencies, builds and restarts like a deploy. Follow `state` (`trigger: "rollback"`).

#### `POST /api/hooks/deploy/{app_id}`
No login and no CSRF: the request proves itself. Accepts GitHub, Gitea and Forgejo (`X-Hub-Signature-256` / `X-Gitea-Signature`, an HMAC-SHA256 of the body with the secret), GitLab (`X-Gitlab-Token`), or `Authorization: Bearer <secret>` / `X-Venvy-Secret` from your own CI. Any failure answers `401` the same way. A `ping` answers `{ "pong": true }`; with `auto_deploy` off, for a push to another branch, a push of a tag, a push that deleted the branch, while the app is being set up, or for an event other than a push (the host's `X-GitHub-Event` / `X-Gitea-Event` / `X-Forgejo-Event` / `X-Gitlab-Event` header; a request without one counts as a push), `{ "deployed": false, "reason": … }`; otherwise it deploys (`{ "deployed": true }`). 60 requests a minute per client address.

#### `POST /api/apps/{app_id}/duplicate`
`require_operator`. `{ "name" }` (default "<name> copy"). Copies the files (as a snapshot), every setting (run, build, deploy, health, limits, sandbox, secrets), the variables and the workers and replicas; builds a fresh environment. Not copied: port, domain, public routes, the push-hook secret and auto-deploy, previews, logs, history. A Compose app can be copied by an admin only (`403`); a worker or replica can't be copied on its own (`400`). Answers `{ "job_id", "app_id" }`.

#### `POST /api/apps/{app_id}/venv/rebuild`
`require_operator`. `{ "version": "3.12" }` (`""`: the system `python3`; must be one of `versions` of the python entry in `GET /api/runtimes`). Deletes the virtualenv, builds it again, reinstalls `requirements.txt`. The app must be stopped (`409`). Answers `{ "job_id" }`. `POST /api/apps/upload` also takes `python_version`.

### 5.12 Monitoring — health, history, disk, alerts, domains

**Health check.** With `healthcheck_path` set, Venvy requests it on the app's port every `health_interval` seconds (after 15 s of grace following a start); any answer below 400 is healthy. After `health_failures` failures in a row the app is *unhealthy*: `app_unhealthy` is sent and, with `health_restart`, the app is restarted. `app_recovered` follows when it is healthy again. `GET /api/apps` carries `health` (`status` healthy | unhealthy | unknown, `failures`, `code`, `error`, `checked_at`, `since`) for a running app with a check.

#### `GET /api/apps/{app_id}/metrics/history?minutes=60` · `GET /api/system/metrics/history?minutes=60` (admin)
One sample a minute, kept 7 days (`VENVY_METRICS_RETENTION_DAYS`), averaged into at most 240 points: `{ "samples": [{ "ts", "cpu", "mem", "disk" }] }`. For an app `cpu` is percent of one core, `mem` and `disk` bytes; for the host `mem` and `disk` are percentages.

#### `GET /api/apps/{app_id}/disk?refresh=false`
`{ "bytes", "limit_mb" }` — what the app's folder takes (measured at most every ten minutes unless `refresh=true`).

#### `GET|POST /api/system/alerts` · `PUT|DELETE /api/system/alerts/{id}` (admin)
`{ "app_id": 0, "metric": "cpu|memory|disk", "threshold", "minutes", "enabled" }`. `app_id` 0 is the host (threshold in percent); for an app, CPU is percent of one core and memory and disk are MB. Fires (`alert_fired`) when the minute averages stay above the threshold for `minutes`, clears (`alert_cleared`) when back under. Each app's `disk_limit_mb` alerts the same way.

#### Domains
An app with a `domain` is served for requests that reach Venvy's own port with that name in the `Host` header (HTTP and WebSocket), without Venvy's login; `503` while the app is not running, `502` if it does not answer. `X-Forwarded-For/Host/Proto` are set by Venvy (any the client sent are dropped), and `X-Venvy-Proxy-Secret` is never passed on. Only exact matches are proxied, and never a name Venvy itself has been signed in to under: such a name can't be set as an app's `domain` (`400`). Venvy does not do TLS: point the name at this server, or at a tunnel or TLS proxy in front of it.

### 5.13 Scheduled jobs — `/api/apps/{app_id}/jobs`

`GET` (any role; viewers do not get `command` or `last_output`), `POST`, `PUT …/{job_id}`, `DELETE …/{job_id}`, `POST …/{job_id}/run`. Body: `{ "name", "schedule", "command", "timeout": 600, "enabled": true }`. `schedule` is a five-field cron expression (`*`, lists, ranges, steps, month and weekday names, `@daily` and friends; server time). The command runs through `sh -c` in the app's folder, as its user, with its environment (and the shared variables); a run that is still going is not started again, and a run that was due while Venvy was down is skipped. A failure or timeout sends `job_failed`. Jobs carry `next_run`, `running`, `last_run_at`, `last_status` (`ok`, `failed`, `timeout`), `last_exit_code`, `last_duration` and the last 8 KB of `last_output`.

### 5.14 Notifications, activity, shared variables, backups schedule (admin)

#### `GET /api/system/notify` · `POST` · `PUT /{id}` · `DELETE /{id}` · `POST /{id}/test`
Channels: `{ "name", "kind", "config", "events", "enabled" }`. Kinds and their `config`: `webhook` (`url`, `secret` — requests are signed `X-Venvy-Signature: sha256=<hmac of the body>`), `slack` (`url`), `discord` (`url`), `ntfy` (`url`, `topic`, `token`), `telegram` (`bot_token`, `chat_id`), `email` (`host`, `port`, `security` starttls|ssl|none, `username`, `password`, `from`, `to`). Settings are stored encrypted; secrets come back as `***`, and sending `***` back keeps the stored value. `events` is `*` or a comma-separated list of: `app_crashed`, `app_crash_loop`, `app_unhealthy`, `app_recovered`, `deploy_ok`, `deploy_failed`, `deploy_rolled_back`, `backup_ok`, `backup_failed`, `job_failed`, `alert_fired`, `alert_cleared`. The webhook body is `{ "event", "title", "body", "level", "app_id", "app", "time" }`.

#### `GET /api/audit`
`limit` (≤500), `offset`, `user`, `action` (prefix), `q` (in the detail), `since_hours`. `{ "total", "entries": [{ "id", "ts", "user", "action", "detail", "ip" }] }`, newest first, kept 180 days (`VENVY_AUDIT_RETENTION_DAYS`).

#### `GET|PUT /api/system/shared-env`
`{ "vars": { … } }` — environment variables every app receives; an app's own variables win. Applies when an app (or a job, a build, or a terminal) starts.

#### `GET|PUT /api/system/backup/schedule`
`{ "schedule": "0 3 * * *", "keep": 7 }` (empty schedule = off). `GET` adds `next_run`, `last` (the last scheduled run: `ok`, `file`, `size`, `remote`, `error`) and `remote` (masked). The schedule makes the same full backup as `POST /api/system/backup`, deletes the oldest of *its own* beyond `keep`, and sends it off-site when that is set up. `POST /api/system/backup/schedule/run` runs it now.

#### `PUT|DELETE /api/system/backup/remote` · `POST /api/system/backup/remote/test` · `POST /api/system/backups/{filename}/upload`
Off-site copy, one of: `{ "kind": "s3", "endpoint", "region", "bucket", "prefix", "access_key", "secret_key" }` (AWS or any S3-compatible service; Signature V4; up to 5 GB), `{ "kind": "webdav", "url", "username", "password" }`, `{ "kind": "scp", "host", "port", "user", "path", "private_key" }`. Secrets are encrypted and masked like channels'. `test` uploads a small file (with the saved settings, or those in the body); `…/upload` sends an existing backup (`{ "job_id" }`).

### 5.15 API tokens and app access

#### `GET|POST /api/tokens` · `DELETE /api/tokens/{id}`
Needs a browser session, not a token. `POST { "name", "scope": "full|read", "expires_days" }` returns the token **once**: `venvy_…`. Use it as `Authorization: Bearer venvy_…` (no CSRF token, no cookie). A token acts as its owner — role and app access — a `read` token only for `GET`/`HEAD`; it cannot make tokens, change the password or touch 2FA, and an invalid token never falls back to a cookie. Only a hash is stored; `last_used_at` is kept.

#### `PUT /api/users/{user_id}/access` (admin)
`{ "all_apps": false, "app_ids": [1, 3] }`. A user without `all_apps` sees and reaches only those apps — and the ones they create. Everything under `/api/apps/{id}/…` (files, logs, packages, terminal, jobs, deploy…) answers `404` for an app they may not use, and it is absent from `GET /api/apps` and the port list. Admins always have every app. `GET /api/users` shows `all_apps` and `app_ids`.

#### `GET /api/apps/{app_id}/env-history`
Operators and admins. Who added, removed or changed which variables, newest first — names only, never values.

#### `GET /api/apps/{app_id}/logs/search?q=&regex=false&case=false&limit=200&context=0` · `GET /api/apps/{app_id}/logs/download`
Search runs over the app's current and rotated log files, oldest first, in a separate short-lived process so that a pathological regular expression cannot stall Venvy (`408` after 20 s). `download` streams all of them as one text file; it takes `?ticket=` like other downloads.

### 5.16 Updating Venvy — `/api/system/update` (admin)

#### `GET /api/system/update?refresh=false`
`{ "current", "latest", "update_available", "check_error", "checked_at", "supported", "unsupported_reason", "state", "started", "finished", "log": [...] }`. `current` is the running release's tag; `latest` comes from GitHub's API when releases come from GitHub (its latest/download link lags behind a new release for minutes), otherwise from the release server's `VERSION` file; looked up at most once an hour unless `refresh=true`; `checked_at` says when that last happened. `state` is `null`, `requested`, `running`, `ok` or `failed` (the last update's), with the tail of its log; a request the installer's unit has not picked up within two minutes reports `failed`, and a new `POST` asks again.

#### `GET /api/system/update/notes?refresh=false`
`{ "current", "latest", "newer", "releases": [{ "version", "items": [...] }], "error" }`: the sections of the latest release's `CHANGELOG.md` for every release newer than the running one, newest first (`newer: true`); when it is up to date, the latest release's own section (`newer: false`). Fetched again whenever the latest version changes, otherwise at most once an hour.

#### `POST /api/system/update`
Needs a browser session, not an API token. Starts an update to the latest release and answers at once (`400` if this Venvy was not set up by the installer of 4.5.0 or later, `409` while one is under way). Venvy itself only creates the empty file `.update-request` in its data directory; the installer's `venvy-update.path` unit sees it and runs `/opt/venvy/update.sh` as root, which downloads the release, checks its checksum and its signature (against the key the server was installed with) and runs the installer that came with it — the same switch-over and automatic rollback as running the install command by hand. Nothing Venvy writes is passed to that script, so through this a compromised Venvy can at most ask for the official latest release. Venvy restarts during the update: follow it with `GET /api/health`, then this endpoint. Its status and log are in `/opt/venvy/update/`, which only root can write.

### 5.17 Hosting anything — run, build, processes, routes, edge, data, observability

#### App settings (all through `PUT /api/apps/{id}`; blank or `0` clears)
| Field | Meaning |
|---|---|
| `start_command` | argv (shell-style quoting, no shell); `$PORT`, `${X:-default}`, `$$` for `$`; a first word like `./bin/x` is taken from the app folder. Replaces the runtime default. |
| `install_command`, `release_command` | `sh -c` as the app. Install replaces the manifest install; release runs after the build, before the restart, and fails the deploy on a non-zero exit. |
| `build_command` | The same as in `PUT …/git` (`""` clears it): `sh -c` after the runtime's own build. |
| `root_dir` | the app's folder inside the app directory (monorepos). |
| `runtime_version` | `"20"`, `"1.82"`, `"3.13"` … installed under `/api/toolchains` on first use (also read from `.nvmrc`, `package.json` engines, `rust-toolchain(.toml)`, `.python-version`, `.go-version`, `.bun-version`, `.dvmrc`). |
| `container_port` | docker apps: the port inside the container (default 8080). |
| `stop_signal`, `stop_timeout` | `SIGTERM` (default), `SIGINT`, `SIGQUIT`, `SIGHUP`, `SIGUSR1/2`, `SIGWINCH`; seconds before SIGKILL. |
| `health_type`, `health_command`, `health_start_period` | `http` (with `healthcheck_path`), `tcp`, `command` (exit 0), `none`; seconds after a start in which failures don't count. |
| `instances`, `zero_downtime` | replicas behind the proxy (1-32); zero-downtime restarts for a single instance. |
| `deploy_strategy` | `in_place` or `atomic` (build in a copy, switch with `renameat2`, switch back if unhealthy). |
| `spec_from_repo`, `commit_status`, `previews_enabled`, `preview_domain`, `preview_env` (object), `environment` | see `venvy.toml`, commit statuses, previews below. |
| `bind_public` | `false`: only reachable through Venvy (nftables drops other traffic to its ports; `HOST`/`BIND_HOST=127.0.0.1`). |
| `egress_policy`, `egress_allow` | `allow`, `deny` (localhost only), `allowlist` (+ comma-separated IPs/CIDRs). Service mode only. Container apps: `400` for any policy but `allow` on a Compose app, for `allowlist` on a Docker app and for `deny` on a Docker app with a port (Docker's network can't be restricted that way); `deny` on a Docker app without a port runs it with no network. |
| `sandbox`, `pids_limit`, `io_weight`, `nofile_limit`, `disk_limit_action` (`alert`/`stop`), `access_log` | |
| `secret_files` (object name → content), `sops_file`, `vault_path` | written to `$SECRETS_DIR`; decrypted / read at every start into the environment. Never returned (`has_secret_files`). |

Runtimes added: `command` (any executable or start command), `docker` (entrypoint = image, blank = build the Dockerfile), `compose`. `POST /api/apps/upload` also takes `runtime=auto`, `start_command`, `root_dir`, `runtime_version`.

Every process gets `APP_DATA_DIR` (persistent, outside the app folder), `SECRETS_DIR`, `VENVY_APP_ID`, `VENVY_APP_NAME`, `VENVY_ENVIRONMENT`, `VENVY_PROCESS` (workers), `VOLUME_<NAME>` for attached volumes, and the connection variables of the services it uses.

#### `venvy.toml` (and `Procfile`)
Keys: `runtime`, `version`, `root`, `entrypoint`, `start`, `install`, `build`, `release`, `stop_signal`, `stop_timeout`, `instances`, `zero_downtime`, `port` (container port), `[health]` (`path`, `type`, `command`, `interval`, `failures`, `start_period`), `[processes]` (name → command: workers), `[env]` (defaults the app doesn't set itself), `keep` (files an artifact deploy carries over). Applied on every deploy when `spec_from_repo` is on; a Procfile's `web:` becomes the start command and its other lines workers.

#### Processes
`GET /api/apps/{id}/processes` (workers, replicas) · `POST /api/apps/{id}/processes` `{name, command}` (operator) · a process is removed with `DELETE /api/apps/{process id}`. Start/stop/restart of the app apply to all of its processes; a restart rolls through replicas, draining each first.

#### Deploys
`POST /api/apps/{id}/deploy` always deploys (a rebuild when there is no repository) and answers `{"queued": true}` when one is running. `POST /api/apps/{id}/deploy/artifact` (multipart `file`, `?start=true`): a `.tar.gz` of the app's files, swapped in atomically; up to `VENVY_ARTIFACT_MAX_MB` (2048). `GET /api/apps/{id}/previews`. The push webhook creates/deploys/deletes previews for other branches when previews are on.

#### Routes, traffic
`GET|POST /api/apps/{id}/routes`, `PUT|DELETE /api/apps/{id}/routes/{rid}` — `{hostname (may be *.example.com), path_prefix, strip_prefix, kind: proxy|redirect, redirect_to, redirect_code, basic_auth: {user: password} (null keeps, {} clears), ip_allow, rate_limit (per minute per IP), max_body_mb, headers {}, gzip, cache_seconds, tls}`. A hostname that another app is served under (its domain, a route, a tunnel route) can only be routed by someone who manages that app too (409 otherwise). A `proxy` route sends requests to the app's port, so that port must be the app's, as for a domain (§5.12): `409` if another app has it or something else listens on it; changing the port of an app with proxy routes is checked the same way. On a hostname with path routes, requests are matched — and passed on — with the path normalised (escapes of unreserved characters decoded, `.`/`..` resolved, repeated slashes merged); a path with an encoded slash or a backslash is refused there (400). Basic auth allows 10 wrong passwords per minute from one client address; past that the address gets 401 without its password being checked until the minute is over. `cache_seconds` keeps only public `200` answers without `Set-Cookie`, one per set of encodings the client accepts; an answer with `Vary` on anything but `Accept-Encoding` is not kept. `headers` values may not contain control characters other than tab. `GET /api/apps/{id}/access-log?lines=`, `GET /api/apps/{id}/traffic`.

#### Port forwards (admin)
`GET|POST /api/apps/{id}/forwards` `{protocol: tcp|udp, listen_port, target_port, listen_host}`, `DELETE /api/apps/{id}/forwards/{fid}`.

#### Volumes and services
`GET /api/volumes` (each volume's `apps` lists only the apps the user may see), `POST /api/volumes {name}` (admin), `DELETE /api/volumes/{vid}?purge=`, `POST|DELETE /api/apps/{id}/volumes/{vid}` `{read_only}` (admin). `GET /api/services/templates`, `POST /api/services {template, name}` (operator; needs Docker), `GET|POST /api/apps/{id}/services {service_app_id, prefix}`, `DELETE /api/apps/{id}/services/{bid}`.

#### Toolchains
`GET /api/toolchains`, `POST /api/toolchains {kind: node|go|bun|deno|rust|python, version}` (admin, job), `DELETE /api/toolchains/{kind}/{version}`.

#### One-off commands, host jobs, app backups
`POST /api/apps/{id}/run {command, timeout}` (operator, job: `{status, exit_code, duration, output}`). `GET|POST /api/system/jobs`, `PUT|DELETE /api/system/jobs/{id}`, `POST /api/system/jobs/{id}/run` (admin; run as `venvy-app-0`). `GET|POST /api/apps/{id}/backups`, `POST /api/apps/{id}/backups/{name}/restore {settings}` (`403` for a non-admin when the backup's settings would make the app a Compose app; a failed restore starts the app again if it was running), `DELETE …/{name}`, `GET …/{name}/download`.

#### Edge (admin)
`GET /api/system/edge`, `PUT /api/system/edge/caddy {enabled, email, venvy_hosts}` (writes `/etc/caddy/Caddyfile`, validates, reloads; Caddy asks `GET /_venvy/edge-ask?domain=` from loopback before getting a certificate; `enabled: false` takes Venvy's Caddyfile out again, putting back the one that was there before, and reloads), `PUT /api/system/edge/ngrok {token}`, `POST /api/apps/{id}/publish {provider: tailscale|ngrok, mode: serve|funnel, https_port, domain}`, `DELETE /api/apps/{id}/publish/{provider}`.

#### Secrets back-ends, logs, telemetry, status (admin)
`GET|PUT /api/system/secrets {vault_addr, vault_token, vault_namespace, sops_age_key}`. `GET|PUT /api/system/log-targets` (list of `{kind: syslog|journald|loki|http, host, port, protocol, url, token, username, password, apps}`; send `{id}` to keep an existing one). `GET|PUT /api/system/telemetry {otlp_url, otlp_headers, heartbeat_url}`. `GET /api/system/firewall`. `GET|PUT /api/system/status-page {enabled, title, apps}`. `GET|POST /api/monitors` (operator), `PUT|DELETE /api/monitors/{id}` (admin, or an operator with access to all apps) `{name, target: http(s)://… | tcp://host:port, interval, timeout, expect_status, enabled, public}`. Monitors are checked side by side (one that takes its whole timeout holds up neither the others nor the heartbeat); redirects are followed up to 5 hops, never to a link-local or cloud metadata address. `PUT /api/system/secrets` and `PUT /api/system/telemetry` check every field before saving any (`400` for a link-local or metadata address). `GET /api/apps/{id}/uptime`. `GET|PUT /api/system/replication {minutes}`, `POST /api/system/replication/run`.

#### Other servers (admin)
`GET|POST /api/servers {name, url, token}`, `DELETE /api/servers/{id}`, `GET /api/servers/apps`, `POST /api/servers/{id}/apps/{remote app id}/{start|stop|restart|deploy}`.

#### Public
`GET /metrics` (Prometheus; API token or session), `GET /status`, `GET /status.json` (when the status page is on; worked out at most every 10 seconds).

## 6. Data Model Reference

### 6.1 App object

This is the exact shape returned by `GET /api/apps` (array of these), `POST /api/apps/upload`, and implicitly reflected by `PUT /api/apps/{id}`. It is the raw DB row **plus** four computed fields (`local_url`, `metrics`, `access_url`, `url_source`) added at serialization time — nothing is omitted for `admin`/`operator` roles.

```json
{
  "id": 3,
  "user_id": 1,
  "name": "my-flask-app",
  "slug": "my-flask-app",
  "runtime": "python",
  "created_at": "2026-07-01T12:00:00+00:00",
  "updated_at": "2026-07-01T12:00:00+00:00",
  "status": "running",
  "pid": 48213,
  "venv_path": "/path/to/apps/my-flask-app/venv",
  "app_dir": "/path/to/apps/my-flask-app",
  "entrypoint": "main.py",
  "start_on_boot": false,
  "restart_policy": "on-failure",
  "last_exit_code": 0,
  "last_start_time": "2026-08-01T09:00:00+00:00",
  "last_stop_time": null,
  "last_manually_stopped_at": null,
  "port": 8001,
  "manual_ports": "[8001]",
  "detected_ports": "[8001]",
  "external_url": "https://myapp.example.com",
  "env_json": "{\"API_KEY\":\"secret-value\"}",
  "healthcheck_path": null,
  "url_source_pref": "local",
  "memory_limit_mb": 512,
  "cpu_limit_percent": 50,
  "systemd_scope": "app-3.scope",
  "local_url": "http://192.168.1.20:8001",
  "metrics": { "cpu": 1.4, "memory": 62914560 },
  "access_url": "http://192.168.1.20:8001",
  "url_source": "local"
}
```

| Field | Type | Notes |
|---|---|---|
| `id` | int | primary key |
| `user_id` | int | **audit-only** — who created it. Not used for access control; any operator/admin can manage any app. |
| `name`, `slug` | string | |
| `runtime` | string | one of the keys of `GET /api/runtimes` |
| `created_at`, `updated_at` | string (ISO‑8601, UTC) | |
| `status` | string | `stopped` \| `starting` \| `running` \| `stopping` \| `error` |
| `pid` | int \| null | OS process id when running |
| `venv_path`, `app_dir`, `entrypoint` | string | filesystem locations |
| `start_on_boot` | bool | |
| `restart_policy` | string | `never` \| `on-failure` \| `always` |
| `last_exit_code` | int \| null | `-15` after Stop |
| `crashed` | bool | `status` is `stopped` because the process exited with an error or was killed by something other than Stop |
| `last_start_time`, `last_stop_time`, `last_manually_stopped_at` | string (ISO‑8601) \| null | |
| `port` | int \| null | primary port |
| `manual_ports`, `detected_ports` | **string** | ⚠️ JSON-encoded array **as a string**, e.g. `"[8001, 8002]"` — the client must `JSON.parse()` it, it is not a native JSON array. |
| `external_url` | string \| null | set when a Cloudflare route is published |
| `env_json` | **string** | ⚠️ also a JSON-encoded object **as a string** (`"{}"` if empty), must be `JSON.parse()`'d client-side. For `admin`/`operator` this is the **decrypted plaintext**; see the redaction note below. |
| `env_redacted` | bool | **only present when secrets are hidden** (i.e. caller is `viewer`) — `true` if the app has any env vars set, even though `env_json` itself will just be `"{}"`. Not present at all for `admin`/`operator` responses. |
| `env_unreadable` | bool | **only present when secrets are shown** — `true` if env vars are stored but cannot be decrypted (the `.venvy_key` was lost or replaced). `env_json` is then `"{}"`; the app refuses to start until the variables are re-entered or the key restored, and clients must not save `{}` back |
| `healthcheck_path`, `health_interval`, `health_failures`, `health_restart` | string \| null, int, int, bool | the health check (§5.12) |
| `health` | object \| null | *(computed)* live health state of a running app that has a check |
| `git_configured`, `git_has_token` | bool | *(computed)* a repository / token is set. `git_auth` and `webhook_secret` are never returned. |
| `build_command`, `git_url`, `git_branch`, `auto_deploy` | | deploy settings (§5.11); `last_deploy_at`, `last_deploy_status`, `last_deploy_commit` say how the last deploy went |
| `domain`, `runtime_version`, `disk_limit_mb` | string \| null, string \| null, int \| null | own hostname; Python version of the venv; soft disk limit |
| `disk_bytes` | int \| null | *(computed)* last measured size of the app's folder |
| `url_source_pref` | string | `local` \| `public` — the operator's preference for which URL `access_url` should reflect |
| `memory_limit_mb` | int \| null | default `null` = unlimited |
| `cpu_limit_percent` | int \| null | default `null` = unlimited |
| `systemd_scope` | string \| null | set when launched under `systemd-run` |
| `resource_limits_enforced` | bool | *(computed)* `true` if this host has `systemd-run`/`systemctl` and systemd as PID 1 — i.e. whether `memory_limit_mb`/`cpu_limit_percent` are actually enforced rather than just stored. `false` on non-systemd hosts (macOS, most containers). |
| `local_url` | string \| null | *(computed)* `http://<server-lan-ip>:<port>`, or `null` if no port assigned |
| `metrics` | object *(computed)* | `{ "cpu": float, "memory": int }` — a cached last-seen sample from the background metrics collector (**not** a live read; use `GET /apps/{id}/stats` for a fresh one). Defaults to `{"cpu": 0.0, "memory": 0}` if never sampled. |
| `access_url` | string \| null | *(computed)* Resolves `url_source_pref`: `external_url` if pref is `public` and one exists, else `local_url`, else `null`. This is the URL a frontend should show as "open app". |
| `url_source` | string \| null | *(computed)* `"cloudflare"` \| `"local"` \| `null`, matching how `access_url` was derived. |

### User
`id`, `username` (unique), `password_hash` (scrypt), `role` (`admin`\|`operator`\|`viewer`), `totp_enabled`, `created_at`.

### CfRoute
Tracks each app's published Cloudflare hostname: `app_id`, `local_port`, `hostname`, `cf_route_id`.

---

## 7. Operational Notes

- **Resource isolation:** apps are launched under `systemd-run` when available, applying `memory_limit_mb` / `cpu_limit_percent` as hard caps.
- **Backups:** `POST /api/system/backup` produces one self-contained archive — `data.db`, the `apps/` directory, and `.venvy_key` — so both backup and restore go entirely through the API/UI now; no shell access to the server is needed for either. `POST /api/system/backup/restore/{filename}` restores a full backup onto a *live* server in place (stops all apps, swaps the files, restarts the process). The old manual "copy three artifacts into a fresh working directory" procedure documented in `main.py`'s top-of-file docstring still applies for the one case an API call fundamentally can't cover: standing Venvy back up on a *new* or *replacement* host where no Venvy instance is running yet to call the API on.
- **Per-app users (the installer's default for a new install; `--shared-user` turns them off):** `VENVY_APP_USERS=1`, with Venvy running as root on Linux. Each app then gets a locked system user `venvy-app-<id>` that owns only its own directory (`0700`; `apps/` and `apps/<uid>/` are `0711`). The app's process, its terminal, and every venv/pip/cargo run for it execute as that user, so an app, or a terminal opened on it, can no longer read `data.db`, `.venvy_key` or other apps. Without it, everything runs as Venvy's own OS user and "operator" access is effectively full access to the host account. Rust apps need `cargo` installed system-wide (e.g. `apt install cargo`), not in root's home.
- **Data files:** `data.db`, `.venvy_key` and backups are created `0600`/`0700`.
- **Crash loops:** automatic restarts back off 5 s → 10 s → … → 5 min, and reset after an app has stayed up for 60 s. A manual start resets it immediately.
- **Stopping:** an app gets `SIGTERM` and `VENVY_STOP_GRACE_SEC` seconds (default 5) to exit before it is killed. Venvy's own shutdown stops every app the same way, all at once.
- **After a crash of Venvy itself:** apps that were left running without it (their output pipe is gone, nothing collects their logs) are restarted when Venvy comes back, so that everything running is supervised again.
- **Backups of a running server:** files that disappear or change while they are archived are skipped or padded instead of failing the backup; the number skipped is logged. A restore moves the current `apps/` aside and only removes it once the database and key are in place, and puts it back if they could not be loaded.
- **Moved data directory:** app records store absolute paths. If a backup is restored on a host whose data directory is elsewhere, the records are pointed at this server's `apps/` on the next start (virtualenvs created under the old path may still need `python -m venv --upgrade`).
- **Locked out:** from the data directory, as the service user, `python main.py --reset-password USERNAME` and `python main.py --disable-2fa USERNAME` change an account directly and sign it out everywhere. For an installed service: `cd /var/lib/venvy && sudo /opt/venvy/current/.venv/bin/python /opt/venvy/current/main.py --disable-2fa admin` (with `--shared-user`: `sudo -u venvy`).
- **PID reuse:** Venvy records each app process's start time next to its PID and never signals a process whose start time differs (e.g. after a reboot the PID now belongs to something else).
- **Password hashing:** scrypt (`n=16384, r=8, p=1`); legacy PBKDF2-HMAC-SHA256 hashes are still verifiable for backward compatibility.
- **Security headers:** every response includes `X-Content-Type-Options`, `X-Frame-Options: DENY`, a restrictive `Content-Security-Policy`, and related hardening headers; responses to HTTPS requests (see the `session` cookie in §2.1) also `Strict-Transport-Security`. The CSP allows no inline script: the UI's markup names its handlers in `data-on-*` attributes (`web/static/js/head/actions.js`), which can only call the UI's own functions. WebSockets may only go back to the same host.
- **No API browser:** FastAPI's `/docs`, `/redoc` and `/openapi.json` are switched off; this document is the API reference.

---

## 7a. Installing and Updating

On a fresh Debian 12+ / Ubuntu 24.04+ machine:

```
curl -fsSL https://github.com/nikolaus018/venvy/releases/latest/download/install.sh | sudo bash
```

Options follow `bash -s --`, e.g. `… | sudo bash -s -- --host 127.0.0.1 --port 8080`
(`--version TAG`, `--with-rust`, `--with-node`, `--with-go`, `--with-bun`, `--with-deno`, `--with-php`, `--with-ruby`, `--with-java`, `--with-all`, `--shared-user`, `--app-users`, `--allow-downgrade`, `--uninstall`). The installer adds
missing system packages, runs the service as root with one Unix user per app (`--shared-user`: as a `venvy` system user), puts the code in
`/opt/venvy/releases/<version>/` (with its own Python venv), data in `/var/lib/venvy/`,
settings in `/etc/venvy/venvy.env`, and a `venvy` systemd service that starts at boot.

Running the same command again updates: the release is downloaded, checked against its checksum and signature and
prepared beside the running one, the database is snapshotted into `backups/`, the service is
switched over, and it is switched back automatically if `/api/health` does not answer.
From 4.5.0 on, an admin can also start this from the UI (System → Venvy → Update; see §5.16).
An installation that predates the installer keeps its data directory where it is.

Releases are built by `.github/workflows/release.yml` when a `v*` tag is pushed.

## 8. Source Layout

```
main.py                 entry point: dependency check, banner, `python main.py --host … --port …`
venvy/                  the backend package (see venvy/__init__.py for one line per module)
  config, crypto, models, db, auth, safefs, isolation, jobs, process, apps,
  terminal, backup, cloudflare, settings, uploads, startup, webui, app,
  runtimes (what each runtime runs and how its packages are managed),
  deploy (git deploys, snapshots, rollback), monitor (health, history, alerts),
  notify (channels), scheduler + cron (jobs and scheduled backups), remote_backup
  (S3/WebDAV/scp), proxy (app domains), audit, shared_env
  runtime_assets/       helper programs run for apps: the static file server, the PHP router,
                        the log search
  api/                  one APIRouter per resource: auth, users, apps, files, system,
                        cloudflare, terminal, deploy, cron, ops, tokens, logs
web/
  index.html            page skeleton; `<!-- include: partials/x.html -->` lines are expanded
                        on the server (venvy/webui.py), so the browser gets one document
  partials/             markup per view: sidebar, dashboard, tabs/*, system-view, modals/*
  static/css/app.css    styles
  static/css/tailwind.css  Tailwind, built by scripts/build-css.sh from tailwind.config.js
                        and committed (run it after changing class names; CI checks it)
  static/js/*.js        one script per feature, plus api.js (API client + shared state);
                        classic scripts sharing one global scope, loaded in the order
                        index.html lists them — no build step for scripts
  sw.js                 service worker (served at /sw.js)
scripts/build-css.sh    rebuilds web/static/css/tailwind.css (needs Node.js; Venvy does not)
scripts/emulator.py     fake backend for UI development; serves the same web/ tree
scripts/screenshots.py  retakes docs/screenshots/ from a real Venvy with demo apps
scripts/sign-release.sh signs and publishes a release (maintainer's machine only)
docs/API.md             this file
tests/                  end-to-end suite: `tests/run_all.sh`
install.sh              installer / updater (see "Installing and Updating")
requirements.txt        Venvy's own Python dependencies, pinned
.github/workflows/      release.yml builds and publishes a release on a v* tag
```

A frozen build must bundle `web/` next to the executable's code.

## 9. Quick Reference Table

| Method | Path | Min. role |
|---|---|---|
| GET | `/api/health` | none |
| GET | `/api/auth/status` | none |
| POST | `/api/auth/setup` | none (first run only) |
| POST | `/api/auth/login` | none |
| POST | `/api/auth/logout` | none (session revoked only with valid key) |
| PUT | `/api/auth/password` | authenticated (browser session) |
| GET | `/api/auth/totp/setup` | authenticated (browser session) |
| POST | `/api/auth/totp/setup/confirm` | authenticated (browser session) |
| POST | `/api/auth/totp/disable` | authenticated (browser session) |
| GET/POST | `/api/tokens` | authenticated (browser session) |
| DELETE | `/api/tokens/{id}` | authenticated (browser session) |
| GET | `/api/users` | admin |
| POST | `/api/users` | admin (browser session) |
| PUT | `/api/users/{id}` | admin (browser session) |
| DELETE | `/api/users/{id}` | admin (browser session) |
| PUT | `/api/users/{id}/access` | admin (browser session) |
| GET | `/api/runtimes` | viewer |
| GET | `/api/apps` | viewer |
| POST | `/api/apps/upload` | operator |
| PUT | `/api/apps/{id}` | operator |
| DELETE | `/api/apps/{id}` | operator |
| POST | `/api/apps/{id}/control` | operator |
| POST | `/api/apps/{id}/duplicate` | operator |
| POST | `/api/apps/{id}/venv/rebuild` | operator |
| GET | `/api/apps/{id}/env-history` | operator |
| GET | `/api/apps/{id}/stats` | viewer |
| GET | `/api/apps/{id}/metrics/history` | viewer |
| GET | `/api/apps/{id}/disk` | viewer |
| GET | `/api/apps/{id}/files/tree` | operator |
| POST | `/api/apps/{id}/files/op` | operator |
| GET | `/api/apps/{id}/files/download` | operator |
| POST | `/api/apps/{id}/files/upload` | operator |
| POST | `/api/apps/{id}/files/upload/chunk` | operator |
| GET | `/api/jobs/{job_id}` | any (own jobs + app access) |
| POST | `/api/auth/download-ticket` | any |
| DELETE | `/api/apps/{id}/files/upload/{upload_id}` | operator |
| GET | `/api/apps/{id}/packages` | viewer |
| POST | `/api/apps/{id}/packages` | operator |
| DELETE | `/api/apps/{id}/packages/{name}` | operator |
| POST | `/api/apps/{id}/packages/sync` | operator |
| GET | `/api/apps/{id}/logs` | viewer |
| GET | `/api/apps/{id}/logs/search` | viewer |
| GET | `/api/apps/{id}/logs/download` | viewer |
| DELETE | `/api/apps/{id}/logs` | operator |
| GET | `/api/apps/{id}/scan-imports` | operator |
| GET | `/api/apps/{id}/deploy` | viewer (logs/build_command redacted) |
| POST | `/api/apps/{id}/deploy` | operator |
| PUT | `/api/apps/{id}/git` | operator |
| POST | `/api/apps/{id}/git/key` | operator |
| POST | `/api/apps/{id}/git/webhook-secret` | operator |
| GET | `/api/apps/{id}/releases` | viewer |
| POST | `/api/apps/{id}/releases` | operator |
| DELETE | `/api/apps/{id}/releases/{release_id}` | operator |
| POST | `/api/apps/{id}/releases/{release_id}/rollback` | operator |
| POST | `/api/hooks/deploy/{app_id}` | webhook secret |
| GET | `/api/apps/{id}/jobs` | viewer (command/output redacted) |
| POST/PUT/DELETE | `/api/apps/{id}/jobs[/{job_id}]` | operator |
| POST | `/api/apps/{id}/jobs/{job_id}/run` | operator |
| GET | `/api/audit` | admin |
| GET | `/api/system/info` | viewer |
| GET | `/api/system/update` | admin |
| GET | `/api/system/update/notes` | admin |
| POST | `/api/system/update` | admin (browser session) |
| GET | `/api/system/ports` | operator |
| GET | `/api/system/metrics` | admin |
| GET | `/api/system/metrics/history` | admin |
| GET/PUT | `/api/system/shared-env` | admin |
| GET/POST/PUT/DELETE | `/api/system/alerts[/{id}]` | admin |
| GET/POST/PUT/DELETE | `/api/system/notify[/{id}]` | admin |
| POST | `/api/system/notify/{id}/test` | admin |
| POST | `/api/system/backup` | admin |
| GET | `/api/system/backup/status` | admin |
| GET/PUT | `/api/system/backup/schedule` | admin |
| POST | `/api/system/backup/schedule/run` | admin |
| PUT/DELETE | `/api/system/backup/remote` | admin |
| POST | `/api/system/backup/remote/test` | admin |
| POST | `/api/system/backups/{filename}/upload` | admin |
| POST | `/api/system/backups/upload/chunk` | admin |
| DELETE | `/api/system/backups/upload/{upload_id}` | admin |
| GET | `/api/system/backups` | admin |
| GET | `/api/system/backups/{filename}/download` | admin |
| DELETE | `/api/system/backups/{filename}` | admin |
| POST | `/api/system/backup/restore/{filename}` | admin (browser session) |
| GET/PUT | `/api/system/settings/{key}` | admin |
| POST | `/api/system/settings/batch` | admin |
| GET | `/api/system/cloudflare/status` | operator |
| POST | `/api/system/cloudflare/test` | admin |
| GET | `/api/system/cloudflare/zones` | operator |
| GET | `/api/apps/{id}/tunnel` | viewer |
| GET | `/api/apps/{id}/tunnel/check` | operator |
| POST | `/api/apps/{id}/tunnel/publish` | operator |
| DELETE | `/api/apps/{id}/tunnel/publish` | operator |
| WS | `/api/apps/{id}/terminal` | operator |
