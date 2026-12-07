# Changelog

What changed in each release, newest first. Venvy shows the sections newer than
the version it runs under System → Venvy → What's new, and the release on GitHub
uses the same text. Every release needs its section here: the release workflow
stops without one.

## v5.2.1

- The app's ⋯ menu (Rename, Duplicate, Back up, Delete) opens in full under its button. It sat inside the header's row of buttons, which scrolls sideways on narrow screens: it was cut off at the header's height, so only its first item showed, and opening it scrolled Start, Stop and Open out of view. It closes when the page scrolls or the window is resized.

## v5.2.0

Venvy is easier to find your way around: a home page with every app, apps straight from a Git repository, one way to save, and buttons that say what they do. From a review of the whole UI and code base (docs/review-2026-12-07.md).

- **Home.** After signing in you see every application as a card: its status, where it is reached, its runtime, CPU and memory, its last deploy, and Start or Restart and Open. **All applications** in the sidebar (or the Venvy name, or the back button) brings you back to it. With no apps yet it says how to host the first one.
- **New application from a Git repository.** The dialog asks where the code is: a Git repository (address, branch, an access token for a private one) or uploaded files. From a repository the app is created, deployed and started in one go, and its Deploy tab shows the log. An ssh address gets its deploy key straight away. A repository address, branch or token that is refused is reported before anything is created. The API takes the same: `git_url`, `git_branch` and `git_token` on `POST /api/apps/upload`.
- **Keep it running**, on by default for new apps: restarted after a crash and started when the server boots. Apps used to be created with neither.
- **One way to save.** While a setting is changed and not saved, a bar at the bottom says on which tabs ("Unsaved changes in Health, Network") with **Discard** and **Save changes**. The Save in the tab bar and the Save buttons of those cards are gone (they all saved every tab's changes at once). The amber dot is only on the tabs that have a change.
- **Start, Restart and Stop** in the app's header are labelled, and only the ones that apply are shown.
- **Rename** is in the app's ⋯ menu and changes the name only; the name card left the Overview.
- A new app's **Overview** lists the steps left: add the code, start it, put it online.
- The **Deploy tab** reads top to bottom: deploy, source, build and run, deploy on push, releases. Without a repository its button is **Rebuild** and says what that does.
- The Overview follows the app: a crash, a start from elsewhere or a deploy from a push shows without opening it again.
- Signing out stops the page's background requests first (they asked the server once more without a session).
- Saving an app's settings with a new domain or port no longer holds every other change to the database up while the port is checked.
- **Users** sits next to System at the bottom of the sidebar.

## v5.1.2

Fixes from a review of the whole code base (docs/review-2026-12-03.md).

- A restore that fails while loading the backup's database leaves the server exactly as it was. The apps' data (`$APP_DATA_DIR`) and the shared volumes used to be replaced, and the current ones deleted, before that step: a failure there left the backup's data under the current database. A restore cut off by a crash in the middle is put right at the next start.
- An atomic deploy whose build fails puts back the settings and workers the new code's `venvy.toml` or Procfile brought in; the app kept running its old code with the new start command and workers.
- Deleting an app no longer holds every other change to the database up while its Docker image is removed (up to a minute, after which other saves failed with "database is locked").
- URL monitors are checked side by side. A monitor that took its whole timeout used to hold up the others and the heartbeat, so the heartbeat service could report a healthy host as down. Redirects are not followed to cloud metadata addresses.
- Duplicating an app copies every setting (start, install and release commands, root folder, health check, stop signal, limits, sandbox, egress, secrets …) and its workers and replicas; it used to copy only a few, and a copy of an app with a start command didn't start. A Compose app can be duplicated by an admin only.
- **Manage Users → Edit:** an admin can change another user's role, set a new password for them, or switch their two-factor authentication off (a lost phone). A new role or password signs that user out everywhere. (`PUT /api/users/{id}`.)
- Saving settings of an app that has a domain no longer fails with "Something other than this app is listening" when only another setting changed; the port is checked when the domain or the port changes.
- The disk limit's "Stop the app" holds: an app started again while still over its limit is stopped again (after measuring afresh).
- TCP port forwards pass a half-close on: a client that sends its request and then closes its sending side gets the whole answer.
- Switching Caddy off puts back the Caddyfile from before Venvy wrote its own and reloads Caddy; it used to keep serving Venvy's configuration.
- An app published through Tailscale is followed to its new port when it gets another one at start.
- Telemetry and secrets back-end settings check every field before saving any: a refused address no longer saves half the form or answers with an error 500.
- Viewers no longer see an app's start, install, release and health commands (they carry passwords as often as the build command, which was already hidden).
- The settings of v5's features (Vault, SOPS, OTLP, heartbeat, status page, replication, log shipping, edge) can't be overwritten through the generic settings API past their own checks.
- Host jobs: a request with a missing field gets a 422 instead of an error 500; at most 50, and changes and runs are in Activity.
- Changing a monitor, detaching a volume, unbinding a service, unpublishing from Tailscale/ngrok and deleting an app backup appear in Activity.
- Restart says "Restarted" once the app has restarted, not on the first look. The Deploy tab follows a deploy started by a push or a queue live.

## v5.1.1

Fixes from a review of the whole code base (docs/review-2026-11-27.md).

- Apps served on a domain or route no longer send compressed answers to clients that didn't ask for them. Venvy's proxy let its HTTP library ask the app for gzip on every request without an `Accept-Encoding`, and passed the gzip on: curl, many monitoring checks and simple clients got unreadable bytes from any app that compresses by itself.
- The proxy's cache keeps one answer per encoding the client takes. With the route's own gzip off and an app that compresses by itself, the first visitor's gzip answer could be served to clients that can't read it. Answers that vary on more than the encoding (`Vary: Cookie`, a language, `*`) are no longer cached.
- A route's basic auth allows ten wrong passwords a minute from one address; past that the address is refused until the minute is over. A changed or removed password stops working at once (a correct one was remembered for five minutes). Unknown user names take as long to refuse as wrong passwords.
- Uploading a large artifact no longer holds up every other request while the archive is checked, and an upload that is cut off leaves no file behind. Unpacking an artifact that stalls is stopped after 20 minutes instead of holding the deploy for ever.
- The public status page is worked out at most every ten seconds, however often it is asked for.
- UDP port forwards open one connection to the app per client, also when a client sends several datagrams at once; those used to each open one and leave all but the last behind.
- A route's extra headers can't contain control characters (they made every response on the route fail).
- Polling keeps the unsaved-changes marker of the settings in step again, and a viewer's settings fields are shown read-only again; both still looked for the Settings tab v5.1 removed.
- `PUT /apps/{id}` with the same port twice in `manual_ports` stores it once.

## v5.1.0

An app's tabs are reorganised: one tab per question, every setting in one place, and features nobody has set up take one line.

- **The app's tabs** are Overview, Code, Deploy, Network, Config, Health, Data, Logs and Jobs (keys 1–9). The Settings and Hosting tabs are gone; links and bookmarks to them still work (Settings opens the Overview, Hosting opens Deploy).
  - **Overview:** status, health right now, where the app is reached (addresses and hostnames), the last deploy, what it runs, and the usage charts.
  - **Code:** the terminal, files and packages, in a row of their own under the tabs.
  - **Deploy:** source (repository, token, key), deploy on push, releases, and **Build and run**: runtime, entrypoint, version (for Python the version picker with Rebuild), start, install, build and release commands, root folder, container port. Then processes, deploy options with artifact upload, and previews and commit statuses.
  - **Network:** the port and whether it is reachable from the network, then **Hostnames**: one list of every name the app is reached under, with what serves it (Venvy's proxy as main domain, route or redirect; the Cloudflare tunnel). The domain, routes and the tunnel are added and changed from that one card. Below: port forwards, Tailscale and ngrok, and the traffic through the proxy.
  - **Config:** the variables, and secrets (files, SOPS, Vault).
  - **Health:** one health-check card with all of its fields (type, path or command, interval, failures, restart, start period; it shows the fields of the chosen type), restarts and stopping (policy, start on boot, stop signal and timeout), limits (memory, CPU, processes, I/O, open files, and the disk limit together with what happens over it), and the sandbox and outgoing connections.
  - **Data:** where data that survives deploys goes, services and volumes, app backups, and export.
  - **Jobs:** scheduled jobs, and **Run once** for a single command.
  - Duplicate and Delete are in the app's ⋯ menu.
- **Every setting is in one place.** The build command was in two tabs (and the Hosting one never saved, fixed in v5.0.6); the language version, the health check, the disk limit and its action, and the restart and stop settings were each split over two. Each card has its own Save; unsaved changes show on the Save button and on the tabs that hold them.
- **System is in sections:** Overview, Backups, Alerts, Network, Platform, Integrations, Access and Venvy, with a row at the top to jump to each.
  - **Backups** starts with what is protected, in plain sentences: whether automatic backups run (and that none do, when that is so), how many backups there are and the newest, whether they are copied off-site, and whether the database is replicated. App backups and releases are named apart.
  - **Alerts** has notifications, monitors, the status page and the heartbeat (now in a card of its own, and it can be switched off again); **Integrations** has log shipping, metrics and OTLP, and other servers.
- **Features with nothing set up take one line** until they are opened: processes, previews, port forwards and Tailscale/ngrok, secrets, services and volumes, toolchains, managed services, volumes, monitors, the status page, the heartbeat, log shipping, metrics, other servers, host jobs, secrets back-ends and replication. The line says what is set up.
- Egress choices a container app can't have aren't offered for it; the sandbox switch isn't shown for container apps.
- Saving settings that change the domain together with anything else takes a moment instead of over 20 seconds, and the domain change appears in Activity again. Its audit entry waited for the database the save itself held, and was dropped.
- "Clear All" under Network → Port marks the form unsaved (it stopped with an error).
- "Logs" next to a worker opens that worker's logs.
- Deleting a monitor or an app backup asks first.

## v5.0.6

- A deploy counts as done only once the app answers. Without a health check it used to be "ok" as soon as the app was still running a few seconds after the restart; a Compose app's site could answer 502 for a while after that. Now a web app's port has to answer (anything but 502, 503 or 504); if it doesn't within the deploy's wait, the previous version is put back. Apps that listen on no port (workers, bots), and apps whose health check is set to None, deploy as before.
- A route (Hosting → Routes) can only send a hostname to the app's own port, as the domain field already could. A route could point a public hostname at any service on the server that listens on localhost, or at another app's port. Moving an app that has routes to a port that isn't its own is refused the same way.
- Two apps are no longer handed the same port. A port an app had but wasn't listening on (stopped, a worker, still starting) went to the next app that started; saving a domain or publishing a hostname for the first one then failed with "also another app's port".
- Which ports are an app's is answered in one place for tunnel publishing, domains, routes, starting, deploys, the free-port search and System → Ports in use. A Compose app's ports are the ones its containers publish: every one of them can now be published through the tunnel (only the first one could), and Ports in use names the app for each.
- Compose apps get their memory, CPU and process limits: each container gets them, as Docker apps already did. They used to apply only to the `docker compose` command, not to the containers.
- An egress policy that Docker can't enforce (any for a Compose app; deny for a Docker app with a port; an allow-list for a Docker app) is refused with the reason, instead of being saved and silently ignored. An app that already has one says so in its log when it starts.
- A Compose app's old containers are removed before its compose file is checked, not after: they can write to the app's folder, and could change it between the check and the start.
- A Compose service's `container_name` must start with the app's own project name (`venvy-app-<id>-`): another app's name made that app fail to start and counted its usage wrong.
- A failed app-backup restore starts the app again and leaves nothing half-unpacked behind; it used to leave the app stopped.
- An operator restoring an app backup with its settings can't turn the app into a Compose app that way (only an admin can make one).
- The build command in Hosting → Run and build is saved. It said "Saved" but kept the old one; only the Deploy tab's field worked.
- Preview apps get a hostname of their own: one that another app, a route, the tunnel or Venvy itself already uses gets a short suffix.
- An operator who may use only some apps can't change or delete monitors any more (they can still add them), and the volume list shows only the apps they can see.
- Docker and Compose builds work when Venvy doesn't run as root (a `--shared-user` install with access to Docker): they were run with root's home, where the Docker CLI found neither its config nor the Compose plugin.
- CI runs a Compose app on real Docker: it deploys one, restarts Venvy, checks the app keeps its port and route, and checks that a broken deploy is rolled back.

## v5.0.5

- A Docker or Compose app keeps its port when the server boots. Docker restarted the app's containers by itself (a `restart:` policy) before Venvy started the app; Venvy took the port they held for someone else's and moved the app to another one, away from its tunnel route and domain. The app's own leftover containers are now removed before its port is checked.

## v5.0.4

- Signing in after a failed attempt clears its "Invalid credentials" message; it used to stay on screen for the whole session.
- On a phone, System → Platform fits the screen: its fields wrap onto a new line instead of pushing the Install, Create, Apply and Save buttons off the card, and long paths and URLs wrap.
- On a phone, the environment-variable editor gives each name a line of its own instead of cutting it to a few letters, and its buttons wrap below the heading.
- On a phone, the Deploy tab's Releases and Deploy headers wrap their buttons below the text instead of squeezing it into a column one word wide.
- The selected tab scrolls fully into view, also on the Settings tab, where the Save button takes part of the row.
- The Hosting tab's artifact file picker looks like the other buttons.
- Manage Users and Backups are as tall as their content instead of a fixed height.
- Keyboard shortcuts lists `8` for the Hosting tab; the System page's subtitle says what it holds; the toolchain picker names languages that can't be installed on the host instead of showing blank.
- Every close button has an accessible name.
- A checkout reports its version as 5.0.4 (it still said 5.0.0).

## v5.0.3

- `--with-docker` makes sure `docker compose build` works: a buildx older than 0.17 (Debian 13 ships 0.13) is replaced with the official release, checksum-verified. Running the installer again fixes an existing server.
- A running Docker or Compose app can publish a hostname through the tunnel: the port its own containers publish counts as the app's, although Docker (not the app's process) listens on it. Compose files may no longer set Compose's own `com.docker.compose.*` labels, which is how a container's app is told apart.
- A Compose app can be created before it has files, also with its compose file named: there is nothing to build or pull until the file is uploaded, and starting without it says which file is missing.

## v5.0.2

- Rust and Go apps created before v5 build again: their old `main.rs` / `main.go` entrypoint was passed to cargo as a binary name ("no bin target named `main.rs`"). It is cleared on start, so the package's own binary (or the module root) is used.
- `--with-docker` installs the `docker` command too: newer Debian and Ubuntu ship it separately (`docker-cli`), so only the daemon was installed and Docker apps and Compose stayed unavailable. Running the installer again fixes an existing server.
- Managed PostgreSQL and MariaDB services start: the database's own user couldn't get into the container's `/data` ("mkdir: can't create directory '/data/pgdata': Permission denied"). A container app's data folder is now `0711` (passable, not listable); an existing one is fixed on its next start.
- CPU and memory of apps that run as their own systemd service (every app on a per-app-users install) are measured again; they showed 0 since v5.0.0.
- A build or install before an app starts writes its output to the app's log as it runs, instead of only when it ends; a first `cargo build --release` no longer looks stuck.

## v5.0.1

- Deploy, rollback and webhook-deploy failures are logged with the app's id and the error on one line, without any text from the request.
- The installer saves the sops release information to a file before reading it, instead of piping a download straight into `python3`.
- `--with-pnpm` no longer installs an unpinned corepack from npm when Node has none (Node 25+); it says what to install instead.

## v5.0.0

Venvy now hosts anything that runs on Linux, not only the ten runtimes' default way of starting.

- **Any command or binary.** A start command (with `$PORT`, `$APP_DATA_DIR` and the app's variables expanded, no shell) replaces the runtime's default for any app, and the new **Any command / binary** runtime runs a program you upload or build. Entrypoints may be paths (`src/app.py`, `bin/server`), and a **root folder** setting serves one project out of a monorepo.
- **Release builds.** Rust apps are built with `cargo build --release` (name the binary for workspaces or several `[[bin]]`) and run from `target/release/`; Go with `go build` (any package, e.g. `./cmd/api`); Java with Maven/Gradle (wrappers preferred) and the built JAR found by itself; Node, Bun and static sites run their `build` script. A build that is missing is made on the first start.
- **Docker and Compose.** Docker apps run an image or build the app's Dockerfile, with the container port published on the app's port, `$APP_DATA_DIR` at `/data`, limits and `no-new-privileges`; Compose apps run `docker compose up` as one project (`$PORT` usable in the file).
- **Managed services:** PostgreSQL, MariaDB, Redis, Valkey, MongoDB, Meilisearch, MinIO and RabbitMQ in one click, with generated credentials, private to the host; an app that uses one gets `DATABASE_URL`, `REDIS_URL`, … at start. Running services dump themselves before every backup.
- **Toolchains:** Node, Go, Bun, Deno, Rust (rustup) and Python (uv) versions installed side by side on first use, checksum-verified, chosen per app or from the repository (`.nvmrc`, `engines`, `rust-toolchain.toml`, `.python-version` …).
- **Package managers:** `npm ci` with a lockfile, pnpm and Yarn (through corepack), uv, Poetry, Pipenv and `pyproject.toml` dependencies. Build caches live outside the app folder (not served, snapshotted or counted twice).
- **Processes:** workers from a Procfile, `venvy.toml` `[processes]` or the Hosting tab; `instances` runs replicas behind the proxy with round-robin load balancing; restarts roll through them one at a time, draining each first, and `zero_downtime` starts a new copy before restarting a single instance.
- **Apps as systemd services** (per-app-users installs): each app is `venvy-app-<id>.service` — it keeps running through Venvy restarts and updates, its output waits in the journal and nothing is lost, and systemd enforces the stop signal and timeout, memory/CPU/tasks/I/O/open-file limits, a sandbox (read-only system, private `/tmp`, other apps and Venvy's data invisible, a system-call filter) and an optional egress policy.
- **Deploys:** atomic deploys build next to the live folder and switch in one step (and back if the app isn't healthy); a release command runs migrations after the build; artifact deploys take a `.tar.gz` from CI (or `ship.py deploy`) and replace the folder as a whole; deploys asked for during a deploy are queued; commit statuses go to GitHub, GitLab and Gitea; preview apps per pushed branch on `<branch>.<preview domain>`; a repository can describe itself in `venvy.toml`.
- **Routing:** more hostnames per app, wildcards, path routes (with prefix stripping), redirects, and per route an IP allow-list, basic auth, rate limit, body limit, response headers, gzip and a cache; access logs and request metrics per app.
- **Edge:** HTTPS on your own domains through Caddy (certificates on demand for every routed name), Tailscale serve/Funnel, ngrok; raw TCP and UDP port forwards.
- **Network:** private apps (reachable only through Venvy, enforced with nftables) and app-to-app isolation on the host.
- **Health checks** by HTTP, TCP or command, with a start period.
- **Secrets:** secret files in `$SECRETS_DIR`, SOPS files from the repository, HashiCorp Vault.
- **Data:** `$APP_DATA_DIR` that survives deploys, shared volumes between apps (ACLs), per-app backup and restore, consistent copies of SQLite databases in every backup (WAL included), full backups now include app data and volumes, and a database standby copied off-site every few minutes.
- **Observability:** log shipping to syslog, journald, Loki or any HTTP endpoint; Prometheus `/metrics` and OTLP push; URL/TCP monitors; uptime history; a public status page; a heartbeat to an external dead-man's switch.
- **Operations:** one-off commands as an app, host-level scheduled jobs, managing other Venvy servers from one, runtime detection on create (`runtime=auto`).
- Installer: `--with-docker`, `--with-caddy`, `--with-uv`, `--with-pnpm`, `--with-maven`, `--with-sops`, `--with-tailscale`, `--with-ngrok`, `--with-everything`; `nftables` and `acl` are always installed.
- Docker Compose is admin-only (it runs through the Docker daemon, as root), and every compose file is rendered as the app's user, checked (no privileged containers, extra capabilities, devices, host namespaces or host paths outside the app) and run from that checked copy.
- Changed: deploying an app without a repository or build command now rebuilds it as it is instead of being refused; every web process gets a `$PORT` (followed to the port it really listens on if it ignores it); the Rust entrypoint is the binary name (was the fixed `main.rs`), Go's is the package (was `main.go`).

## v4.9.5

- Setting an app's custom domain now checks port ownership the same way Cloudflare tunnel routes do, so an app cannot proxy requests to Venvy's own port or another service listening on localhost.
- Creating/deleting users, changing user app access, and restoring a full backup now require a browser session (an API token can no longer perform them), and `POST /api/auth/logout` verifies the session key before revoking the session.
- Viewers no longer receive raw deploy logs in `GET /api/apps/{id}/deploy`; restricted operators only see their own apps' ports in `/api/system/ports`; and background job results enforce current role and per-app access.
- Hardened the WebSocket terminal handshake: IP allowlist, Origin/scheme checks, and pre-auth connection limits run before accepting the upgrade, and viewers are rejected immediately.
- Hardened process isolation, runtime helpers, and file safety: root wrappers (`systemd-run`, `setpriv`) receive only minimal host environment variables and pass the app's environment through an unprivileged helper; dangerous env var names (`PYTHONSTARTUP`, `PYTHONPATH`, `PYTHONHOME`, `PYTHONINSPECT`, `BASH_ENV`, `LD_*`, `DBUS_*`, `SYSTEMD_*`, etc.) are blocked across app env, shared env, and terminal, while ordinary settings such as `SSL_CERT_FILE`, `TMPDIR` and `XDG_*` stay allowed; the PHP router and static file server block dot-segments, `//` bypasses, symlink escapes, and private files (`composer.json`, `logs/`, `app.log`); and backup/restore rejects symlinks in sidecar/staging paths and verifies restored databases and keys before swapping.
- Hardened outbound notifications, off-site backups, and domain proxy: blocked cloud metadata IPs (`169.254.169.254`, `fd00:ec2::254`, etc.), fixed WebSocket proxy hop-by-hop headers and idle timeouts, capped proxy/upload/log-search resource usage, validated `ssh://` URLs and S3/WebDAV/scp inputs, and tightened Cloudflare tunnel ingress locking and DNS cleanup.
- Fixed cron weekday wrap-around ranges (`fri-sun`), stepped start values (`1/2`), wildcard list deduplication (`1,*`), pre-release version ordering, and release/snapshot race conditions.
- Hardened the installer and release pipeline: added hash-verified `requirements.lock` (`pip install --require-hashes`), verified Ed25519 signatures before parsing `.sha256`, enforced fail-closed downgrade protection in `update.sh` before extracting the new installer, enabled switching back from `--shared-user` to `--app-users`, backed up unit files and `update.sh` for rollback, and added systemd hardening directives for `--shared-user`.
- Venvy now refuses to start, with the reason in its log, when per-app users are requested but the host lacks `setpriv`/`useradd`, instead of answering every request with an error.
- Git deploys keep using the host's `https_proxy`/`all_proxy` while still ignoring a proxy written into the app's own `.git/config`.
- Resending the first chunk of an upload no longer hangs it, and an abandoned backup upload no longer keeps its disk space reserved after it is cleaned up.
- Files created or uploaded in an app's folder are now `0600` (the app's own user only) instead of `0644`, and a file path leaving the app's folder by `..` or as an absolute path is refused before anything on disk is looked up.
- Fixed frontend bugs and UX issues: backup restore confirmation guard, toast auto-dismiss loop, disk-full (507) upload reporting, auth form and cache clearing on logout/session expiry, terminal reconnect races, stale app selection races during async fetches, service worker offline fallback and cache cleanup (`venvy-v4`), keyboard shortcuts for viewers, and pinch-to-zoom accessibility.

## v4.9.4

- Scheduled job output is now masked where it is stored and shown, not only in failure notifications. Values of the app's and the shared environment variables (6 characters or longer) appear as `***`.
- A file with backslashes in its name can no longer make a full backup impossible to restore.
- Unsaved editor changes survive a session expiry when the same user signs back in.
- Venvy no longer falls back to a bare command name when `setpriv` or `systemd-run` is missing from the system directories, so an app's `PATH` can't supply them.
- Deleting an app is no longer blocked by zombie processes, and a failed delete leaves its Cloudflare routes in place so it can be retried.
- Changing the destination of a notification channel or off-site backup now asks for its secret again, instead of silently saving without it.
- Opening several files in quick succession can no longer leave the editor stuck on "Loading…".
- The installer shows the setup code whenever no admin exists yet, reads it as the service user, and restarts the running version if the pre-update database snapshot fails.

## v4.9.3

- Minimum supported Python version is now 3.11+ (Debian 12+ / Ubuntu 24.04+).
- Updated pinned dependencies (`fastapi` 0.162.7, `sqlmodel` 0.0.50, `aiohttp` 3.14.5, `python-multipart` 0.0.33).
- Documented `--allow-downgrade` in `README.md` and `install.sh --help`.

## v4.9.2

- Apps can no longer escalate to root through `PATH` or dynamic-linker environment variables. Previously, Venvy launched `systemd-run` and `setpriv` by bare name with the app's own `PATH` (which starts with app-writable folders like `venv/bin`) and environment variables, so a hosted app could plant a fake `systemd-run`/`setpriv` binary or an operator could set `LD_PRELOAD` and run code as root before privileges were dropped. Both wrappers are now resolved from a fixed system path, and dynamic-linker/IPC variables (`LD_*`, `DBUS_*`, `SYSTEMD_*`, `GCONV_PATH`, etc.) are rejected and stripped.
- Package and import-scan commands fail closed if an app's Unix user is missing instead of running as root, and ensure the app user exists first.
- In `--shared-user` mode, the installer/updater no longer runs database snapshots, backup pruning or `.setup-code` reads as root inside `venvy`-owned directories, closing symlink-based privilege escalation and root file-read paths. The updater also refuses to install a release older than the running version unless `--allow-downgrade` is passed.
- The frontend's `data-on-*` action dispatcher now restricts calls to an explicit allowlist of UI handlers (blocking wrapped `fetch()`, `apiJson()`, and `mousemove` on state-changing actions) and an explicit allowlist of safe element/event properties (blocking traversal to `localStorage` or cookies). Backup schedule status text is now HTML-escaped before rendering.
- Entrypoints reject `.`, `..` and leading `-` (preventing static-site directory escape and runtime flag injection); the built-in static server checks symlink containment on `.html`, index, `200.html` and `404.html` fallbacks and blocks `//` open redirects.
- Backup restore normalises archive paths before checking symlink traversal, clears archive ownership in the pre-PEP-706 fallback, and refuses symlinks at `apps/` and `data.db`.
- Cloudflare tunnel port checks now inspect listening sockets across all interfaces (not just `localhost`), roll back DNS failures surgically under the ingress lock, match hostnames case-insensitively, and scope zone listings to the configured account.
- Off-site backup and notification settings no longer reuse masked (`***`) secrets when the destination host/origin changes or SMTP TLS is downgraded to `none`, and outbound webhook/backup HTTP requests no longer follow redirects.
- App deletion now stops and removes the app's Unix user (using `SIGSTOP` before `SIGKILL` to defeat fork loops) before removing files, aborts if `userdel` fails, and failed app-creation rollbacks also remove orphaned `AppAccess` rows.
- Hardened `safefs` (FIFO `O_NONBLOCK` check on copy, fixed-length temp filenames, `fchown` before `fchmod` without SUID/SGID bits, recursion depth cap), chunked uploads (per-upload locking, remaining disk-space checks, post-resolution protected-file checks), and the browser terminal (non-enumerable `.terminal` directory/rc files, ignored app `SHELL`, process-group teardown, `/proc/self/fd` closing).
- Fixed process/concurrency and UI issues: `GET /api/apps` racing `_reap_process`, `rebuild_venv` locking, detached ORM objects in package jobs, subprocess timeout reaping, unbounded in-memory deploy logs, unmasked secrets in scheduled job output/notifications, log-search concurrency limits and `Cache-Control: no-store` on log downloads, `window.open` `noopener,noreferrer`, session-expiry UI cleanup, `fetch` wrapper `Request` handling, and file-open race guards.

## v4.9.1

- Firefox on desktop draws thin, themed scrollbars like the other browsers. It ignored Venvy's scrollbar styling and showed its own wide grey ones — next to the app list, the file list and every scrolling page — and a scrollbar inside the tab bar and toolbars that are meant to have none.

## v4.9.0

- The Deploy tab is reorganised: deploy status and the log first, then Releases, then the repository and build settings, then deploy on push. Releases is no longer buried at the bottom.
- Releases can be deleted, one at a time (trash button; a snapshot's file goes with it). The release that is running now is marked "current" and has no Roll back button.
- Old releases clean themselves up: each app keeps its last 3, 5, 10, 20 or 50 releases (default 10), set on the Releases card or with `keep_releases` on `PUT …/git`. Lowering it deletes the older ones at once, after asking.
- Rolling back to the oldest release that is kept no longer deletes it first. The rollback records what is there now as a new release, which pushed the oldest one out — and its snapshot with it — before it was restored, so the rollback failed. Now the release being restored is spared until the rollback is done. Lowering the limit while a deploy runs leaves the pruning to the end of that deploy.

## v4.8.6

- The first deploy from a repository into an app that already had files (uploaded ones, say) can be undone. It checked the repository out over them without taking a snapshot first, so a failed build or a failed health check had nothing to go back to. Now the old files are snapshotted, and a failure puts them back and removes the half-made checkout.
- A tag push no longer deploys. A push webhook for `refs/tags/…` counted as "no branch named" and deployed the branch; so did a push that deleted the branch. Both now answer `deployed: false` with the reason. A webhook that arrives while the app is still being set up is ignored too, and no deploy or rollback starts during a restore.
- A stored access token is no longer sent to a new host. Changing the repository URL to another host kept the token, so the next deploy sent it there; it is now removed unless a new one comes with the change.
- Values of the app's and the shared environment variables (6 characters or more) are masked in the deploy log, which shows whatever the build prints. Viewers no longer see the build command, as they already did not see job commands. Saving the git settings with an API token no longer returns the webhook secret.
- Snapshots no longer hang when tar has a lot to complain about (many unreadable files): its error output was never read, and once that pipe was full tar stopped for good, and the deploy with it.
- Build-only deploys and snapshot rollbacks no longer record releases that cannot be restored. Each of those pushed a real one, and its snapshot, out of the ten kept: a build-only app kept only five it could go back to.
- Taking a manual snapshot no longer wipes the last deploy's log.
- A deploy or a job cut off by a restart of Venvy no longer shows as running for ever.
- Deleting an app clears what Venvy kept about it in memory. App ids are reused, so the next app with that id was shown the deleted app's deploy log, disk usage and disk alert.
- A resource alert for an app that was stopped starts its count over when the app is back, instead of firing at once. Cron schedules longer than 200 characters are refused.
- `scripts/ship.py` no longer skips a file that was edited but kept its size (`DEBUG=1` → `DEBUG=0`): it compares SHA-256 hashes, which `GET …/files/tree?hashes=true` now reports. `--prune` never deletes SQLite databases (`*.db`, `*.sqlite`, `*.sqlite3`), and a tracked symlink that points out of the checkout is not uploaded.

## v4.8.5

- The clear (×) button in the sidebar's app filter sits inside the field again, centred on it. It had drifted onto the field's right border and a few pixels low.

## v4.8.4

- With System open, the sidebar no longer keeps the app that was open before highlighted. 4.8.1 meant to fix this, but the list skipped redrawing when nothing in its own contents had changed, and opening System was not one of the things it looked at. An app that crashed while its status stayed "stopped" now also gets its red dot without waiting for the next change.

## v4.8.3

- An app's name can no longer contain control characters (a newline, say). Names go into the server log and the audit trail, where one with a newline could write a line that looked like an entry of its own. The audit trail's log line now escapes control characters in whatever it quotes, such as the names of jobs, tokens and hostnames.
- A repository URL longer than 2000 characters is refused before it is checked, as an app's domain over 253 is: neither pattern ever runs on a megabyte of input.

## v4.8.2

- Venvy starts again on Python 3.10 and 3.11 (Ubuntu 22.04, Debian 12), which the installer accepts. Since the runtimes came in, one line used syntax that only Python 3.12 understands, and Venvy stopped at startup with a SyntaxError on anything older. CI now also checks the oldest supported Python.
- An app with the "on failure" restart policy that exits cleanly is no longer started again. When the supervisor noticed the exit a moment before Venvy had collected the process, it took it for a crash: exit code 1 instead of the real one, an "app crashed" notification, and a restart.
- Scheduled backups keep as many as the schedule says. Every backup also pruned all full backups down to `VENVY_BACKUP_KEEP` (10), scheduled ones included, so "keep the last 30" kept 10. The schedule's own backups now only follow its setting, and only names of backups are ever pruned from its list.
- The terminal gets the shared environment variables, like the app, its jobs and its build already did.
- Moving a folder into itself in the file manager says so (400) instead of failing with a server error.
- A push webhook whose body is JSON but not an object no longer answers 500.
- Switching an existing install from one user per app to `--shared-user` ran the service, and so every app, as root: the installer took the service user from the owner of the database, which under per-app users is root. It now hands the data directory over to the `venvy` user and runs as that.

## v4.8.1

- Publishing an app through the Cloudflare tunnel only publishes that app's own port. Before, any port on the server could be put on the internet from an app's Tunnel tab: another app's (one the operator might not even have access to), Venvy's own, or a database listening on localhost because it trusts the machine. A port that is also another app's, or that something other than the app is listening on, is refused too.
- An app can no longer take over Venvy's own address. Venvy now remembers the names it is signed in to under; such a name can't become an app's domain, isn't handed to an app even if one already has it, and can't be published for an app through the tunnel, nor can a tunnel hostname that points at Venvy. Before, an operator reaching Venvy by its LAN address could give an app Venvy's public name, and the next admin to sign in there would have typed their password into the app.
- A hostname in the tunnel that wasn't published from Venvy (another service on this server, or elsewhere) can only be taken over by an admin, and a hostname another app published only by someone with access to that app.
- An app served on its own domain no longer receives `X-Venvy-Proxy-Secret`: with it, the app could have passed for the tunnel and claimed any client address. Forwarding headers the client made up are dropped as well.
- Making a deploy key could hand a root-owned file to the app: the key's folder belongs to the app, which could swap the new key for a link at the right moment and have Venvy (running as root) change the owner of whatever it pointed at, `/etc/shadow` included. The key is now made where only root can reach it and moved into place whole. Showing the public key no longer follows a link the app put there.
- Deleting an app now also ends whatever it left running as its own user (a daemon, a `nohup` from the terminal). Those kept the user from being removed, and a new app that got the same id later would have had them running with its files.
- Copying a folder into itself in the file manager is refused. It used to copy itself into the copy until the disk was full.
- The file list no longer shows the size of a file outside the app that a link points to, nor whether a folder outside it exists.
- Viewers can't run the import scan on the Packages tab any more: it reads the app's source, which a viewer doesn't get to see.
- With the login limiter's table full (tens of thousands of made-up usernames), new failed logins were no longer counted at all. Now the stalest entry makes room.
- Download links that were asked for and never used are cleaned up, and there can be 200 at a time per user.
- An app that crashed shows as crashed (red dot, CRASHED in the list, the "stopped unexpectedly" notice with View logs) instead of just "Stopped": a crashed process is recorded as stopped, so the crash display never came up for the most common crash. The API marks such an app `crashed`. Starting an app that crashes at once now says the start failed instead of waiting half a minute for nothing.
- The terminal on a phone starts at the screen's width; it used to start at 220 columns and garble the first prompt when it was resized a moment later. The prompt shows the path inside the app (`~/static`) instead of the whole data directory.
- The charts in System no longer squash their time labels and end dot to fit the card.
- The CPU and memory bars in System have a light track in the light theme, not a dark one.
- With System open, the sidebar no longer also highlights the app that was open before.
- Uptime over a day reads in days ("27d 8h 26m"), not "656h 17m 10s".
- Logs on a phone: "All logs" has its own icon instead of a second download arrow, and the log and file toolbar buttons are big enough for a finger on touch screens.

## v4.8.0

- Releases are signed, and nothing unsigned is installed. A release is signed on the maintainer's machine with a key that is never on GitHub; the installer and the updater check the signature before they unpack anything (the updater against the key the server was installed with). Before, the only check was a checksum published beside the release, which proved the download wasn't corrupt, but someone who got into the GitHub account could have shipped any update with a matching one. Servers on 4.7.1 and earlier take this update as before, and every update after it is checked.
- A hosted app can no longer pass for another client. Apps reach Venvy over loopback like cloudflared does, so an app could send its own `CF-Connecting-IP` and get past the IP allowlist and the per-address login lockout. Venvy now looks at who owns the connection (Linux): one opened by a hosted app is taken to come from the app itself.
- A backup reads the apps' folders without following anything an app changes under it. An app that swapped one of its folders for a link at the right moment could have had root copy files from elsewhere into the backup, which a restore would then have handed to the app.
- Repeated login lockouts get longer: 5, 10, 20, 40 minutes, then an hour, remembered for a day. At a flat five minutes, someone patient could try about 5,700 passwords a day against one account; now about 480. A correct login clears it.
- The file manager, copies and backups never read a file that is a hard link to someone else's (more than one link, not owned by the folder's owner). Linux refuses to make such links by default; this no longer depends on that setting.

## v4.7.1

- The UI loads faster: its Tailwind CSS is now built ahead of time (24 KB) instead of being generated in the browser on every visit by a 400 KB script. It looks exactly the same.
- The System view on a phone: the disk usage no longer runs into the uptime.

## v4.7.0

- The bundled Tailwind CSS runtime now ships with its license notice (vendor/LICENSE-tailwindcss).
- A new install gives every hosted app its own Unix user. Before, that needed `--app-users`, and by default every app, terminal and package install ran as Venvy's own user: it could read Venvy's database, the key that decrypts every app's secrets, and every other app, so an operator could make themselves admin from a terminal. `--shared-user` keeps the old way. An existing install keeps the mode it has; `--app-users` switches it over.
- The terminal no longer claims to be "JAILED" and unable to reach the host. It now says ISOLATED when the shell runs as the app's own user, and SHARED USER (in amber) when it runs as Venvy's, with what that means.
- Logs on a phone: the filter has a row of its own instead of two characters' room beside the buttons, and the clear button is no longer cut off.
- Bigger tap targets for "Open Menu" and System → Refresh on a phone.
- When an app had crashed, the next app list sent it without its id, name or status, which broke the dashboard until the following refresh.
- File names in the backup panel are escaped, and a push webhook with a garbled signature header answers 401 instead of 500.

## v4.6.1

- What's new showed "Could not reach the release server: ClientResponseError" instead of the release notes. GitHub now sends a 9 KB header with its release downloads, and Venvy's HTTP client refused any header over 8 KB. Updating itself was not affected.
- For the same reason, an app served on its own domain answered 502 when it sent a header over 8 KB. Venvy's HTTP clients now accept headers up to 64 KB.

## v4.6.0

Security hardening before going into production.

- First-run setup needs a one-time setup code. Until the first admin existed, anyone who could reach a fresh install could create that admin and own the host. The code is printed by the installer, logged at startup and kept in `.setup-code` in the data directory until setup is done.
- Cookies are marked Secure and Strict-Transport-Security is sent whenever Venvy is reached over HTTPS, including through the Cloudflare tunnel. Before, both needed `SESSION_COOKIE_SECURE=1`, which a tunnel-only install easily went without. A plain-HTTP LAN address keeps working.
- The Content-Security-Policy no longer allows inline script, so markup that got into a page can't run any. The UI's buttons and fields name their handlers in `data-on-*` attributes instead of `onclick`, and those can only call Venvy's own functions. WebSockets may only connect back to Venvy's own host, no longer to any server.
- `/docs`, `/redoc` and `/openapi.json` are switched off: they showed anyone the full list of API endpoints.
- A new test checks every API route: the session cookie without this session's key gets 401, and viewers and operators get 403 on everything outside their role.

## v4.5.6

- After an update, the Updating window offers "Reload Venvy" again. It used to stop following the update as soon as the new version answered, while the update was still finishing, and lost track of the version it started from.
- The Venvy card shows "An update is under way…" during an update instead of "Not checked yet".
- An update that was asked for but never started (the server's update unit not running) shows as failed, with what to check, instead of waiting for good; Update asks again.
- An update from the UI keeps installing from the fork or mirror Venvy was installed from.
- When the release notes cannot be fetched, What's new tries again next time instead of an hour later.
- v4.5 and v4.5.0 count as the same version.

## v4.5.5

- An update from the UI could stay "running" for good: the installer rewrote the update script while that script was running it, and the old copy went astray. The script is now replaced, never rewritten, and is read whole before it runs.
- A status left at "running" by an update that is no longer running no longer blocks the next one.

## v4.5.4

- A new release shows up at once: Venvy asks GitHub which release is the latest instead of following its download link, which kept pointing at the previous release for a few minutes after each new one.
- The update itself fetches that exact release by name, so it cannot install the previous one by mistake.

## v4.5.3

- What's new showed an older release's notes as new: the notes were cached for an hour, and Check only refreshed the version. They now come from the release on offer and are fetched again when a newer one appears.
- When you are up to date, What's new says so instead of presenting your own release's notes as new.

## v4.5.2

- The Venvy card in System says when it last looked for a new release ("Up to date · checked 3 min ago").

## v4.5.1

- What's new in a release now shows right here in Venvy, for every version newer than yours — no trip to GitHub.

## v4.5.0

- Update Venvy from the UI: System shows the running version and, when a newer release is out, an Update button. It follows the update through Venvy's restart; a version that does not come up is rolled back by itself.
- The update runs as root through a unit the installer sets up. Venvy can only ask for the latest official release, checked against its checksum.
- Releases carry a VERSION file, and the installer is included in the release archive.

## v4.4.2

- An app's CPU now includes short-lived child processes, such as a compiler during a Rust build. It used to show under 1% while the server was at full load.
- On phones, the app's tab bar only scrolls sideways; it could be dragged up and down before.

## v4.4.1

- Git deploys over SSH keep working after switching to one Unix user per app: the app's deploy key is handed to its user.
- The "Restart it" checkbox in the health check settings lines up with the fields next to it.
- Text fields show a single focus ring instead of a doubled one.

## v4.4.0

- Deploy from git: build step, health-checked rollback, releases and push webhooks.
- Monitoring: health checks, metric history, resource alerts and notification channels (webhook, Slack, Discord, ntfy, Telegram, email).
- Scheduled jobs per app, scheduled backups with retention and off-site copies (S3, WebDAV, scp).
- API tokens, per-app user access, an audit trail, shared variables, environment history, log search and download, app domains, disk usage, duplicating an app, and a Python version per app.
