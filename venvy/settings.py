"""Rules for the system settings key-value store: what is secret, what is
reserved, what is encrypted at rest."""
from fastapi import HTTPException

from venvy.cloudflare import _sanitize_cf_value
from venvy.crypto import _encrypt_secret


# Kept by their own API (encrypted JSON or scheduler state), never through the
# generic one: written there, they would skip that API's checks (an outbound
# URL, an age key) or be read back as ciphertext.
_INTERNAL_KEYS = (
    "global_env",
    "backup_remote",
    "venvy_hosts",
    "backup_schedule",
    "backup_keep",
    "backup_scheduled_names",
    "backup_last_scheduled",
    "vault",                # secrets_ext.VAULT_KEY
    "sops_age_key",         # secrets_ext.SOPS_KEY
    "otlp",                 # telemetry.OTLP_KEY
    "heartbeat",            # telemetry.HEARTBEAT_KEY
    "status_page",          # telemetry.STATUS_KEY
    "db_replication",       # replication.KEY
    "log_targets",          # logship.KEY
    "edge_caddy",           # edge.CADDY_KEY
    "edge_tailscale",       # edge.TAILSCALE_KEY
    "edge_ngrok",           # edge.NGROK_KEY
    "edge_ngrok_apps",      # edge.NGROK_APPS_KEY
)


def _is_secret_setting(key: str) -> bool:
    """Settings whose value is never returned by the API once stored."""
    k = key.lower()
    return (
        key == "cf_api_token"
        or (k.startswith("cf_") and ("token" in k or "secret" in k))
        or key.startswith("totp_pending_")
        or key in _INTERNAL_KEYS
    )


def _reject_reserved_setting(key: str) -> None:
    """Keys Venvy keeps its own state under are not settable through the API."""
    if key.startswith("totp_pending_") or key in _INTERNAL_KEYS:
        raise HTTPException(400, f"'{key}' is reserved.")


def _setting_for_storage(key: str, value: str) -> tuple:
    """(cleaned value, value as stored) for a system setting — the one place
    that decides which settings are encrypted at rest."""
    if key.startswith("cf_"):
        value = _sanitize_cf_value(value)
        return value, _encrypt_secret(value)
    return value, value
