"""App helpers shared by the API: naming rules and the API representation."""
import datetime
import re

from fastapi import HTTPException
from sqlalchemy import inspect as sa_inspect

from venvy import monitor
from venvy.crypto import _try_decrypt_secret
from venvy.isolation import _isolation_active
from venvy.models import App
from venvy.process import _app_metrics, _systemd_run_available, get_server_ipv4


def _clean_app_name(name: str) -> str:
    name_clean = name.strip()
    if not name_clean:
        raise HTTPException(status_code=400, detail="App name cannot be empty.")
    if len(name_clean) > 50:
        raise HTTPException(status_code=400, detail="App name must be 50 characters or less.")
    # A name goes into the server log and the audit trail: a newline in it
    # would let whoever names an app write lines of their own there.
    if any(ord(c) < 32 or ord(c) == 127 for c in name_clean):
        raise HTTPException(status_code=400, detail="App name must not contain control characters.")
    return name_clean


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------

def sanitize_slug(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"[\s\W-]+", "-", s).strip("-")
    return s or "app"


_URL_USERINFO_RE = re.compile(r"\A((?:https|ssh)://)[^/@]+@")


def _redact_git_url(url: str) -> str:
    return _URL_USERINFO_RE.sub(r"\1***@", url or "")


def _app_safe(app_row: App, reveal_secrets: bool = True) -> dict:
    """Return App as dict — injects local_url + access_url + live metrics.

    env_json is encrypted at rest and holds real secrets (DB passwords, API
    keys, etc. for the hosted app). reveal_secrets=False redacts env_json,
    build_command, and git_url credentials for read-only viewer callers."""
    # A commit expires the row, and model_dump() reads the instance's dict
    # without reloading: after list_apps() marked a crashed app stopped, the
    # app came back with no id, name or status at all.
    state = sa_inspect(app_row)
    if state.expired_attributes and state.session is not None:
        state.session.refresh(app_row)
    d = app_row.model_dump()
    # Never leave the server: these are credentials for the repository and the push hook.
    d["git_configured"] = bool(d.get("git_url"))
    d["git_has_token"] = bool(d.pop("git_auth", None))
    d.pop("webhook_secret", None)
    d["health"] = monitor.health_info(app_row.id) if monitor.has_check(app_row) else None
    d.pop("secret_files", None)
    d.pop("preview_env", None)
    d["has_secret_files"] = bool(app_row.secret_files)
    d["disk_bytes"] = monitor.cached_disk(app_row.id)
    if reveal_secrets:
        env_ok, env_plain = _try_decrypt_secret(app_row.env_json)
        d["env_json"] = env_plain or "{}"
        # Stored but undecryptable (key lost or replaced). The UI must not
        # present this as "no variables" and save that back over them.
        d["env_unreadable"] = not env_ok
    else:
        d["env_json"] = "{}"
        d["env_redacted"] = app_row.env_json not in ("", "{}")
        # Commands can carry a password inline (a database URL, a token in a
        # header): a viewer gets none of them, as with jobs and the build command.
        for key in ("build_command", "start_command", "install_command", "release_command", "health_command"):
            d[key] = "" if d.get(key) else d.get(key)
        if d.get("git_url"):
            d["git_url"] = _redact_git_url(d["git_url"])
    local_url = f"http://{get_server_ipv4()}:{app_row.port}" if app_row.port else None
    d["local_url"] = local_url
    # Exited by itself with an error, or was killed by something other than
    # Stop (which records -15): the process is gone, but "stopped" alone
    # would not tell anyone that it crashed.
    d["crashed"] = app_row.status == "stopped" and app_row.last_exit_code not in (None, 0, -15)
    d["metrics"]   = _app_metrics.get(app_row.id, {"cpu": 0.0, "memory": 0})
    from venvy import launcher
    d["runs_as_service"] = bool(app_row.systemd_scope and app_row.systemd_scope.endswith(".service"))
    d["resource_limits_enforced"] = launcher.available() or _systemd_run_available()
    # Whether the app, its terminal and its tools run as its own Unix user.
    d["isolated"] = _isolation_active()
    pref = app_row.url_source_pref
    if pref == "public" and app_row.external_url:
        d["access_url"] = app_row.external_url
        d["url_source"] = "cloudflare"
    elif local_url:
        d["access_url"] = local_url
        d["url_source"] = "local"
    else:
        d["access_url"] = None
        d["url_source"] = None
    for key in ("created_at", "updated_at", "last_start_time", "last_stop_time",
                "last_manually_stopped_at", "last_deploy_at"):
        val = d.get(key)
        if isinstance(val, datetime.datetime):
            d[key] = val.isoformat()
    return d
