"""Runtime configuration. Secrets come from Secret Manager -- never from code.

Resolution order for a secret named NAME:
  1. Env var NAME (injected by Agent Runtime / Cloud Run from Secret Manager,
     e.g. ``--set-secrets`` or ``env_vars`` with a secret reference).
  2. Secret Manager lookup of ``projects/$GOOGLE_CLOUD_PROJECT/secrets/<name>``.
No secret value is ever logged.
"""

from __future__ import annotations

import functools
import os

from .observability import log_event


@functools.lru_cache(maxsize=None)
def get_secret(name: str, secret_id: str | None = None) -> str | None:
    if os.getenv(name):
        return os.environ[name]
    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    if not project:
        return None
    try:
        from google.cloud import secretmanager

        client = secretmanager.SecretManagerServiceClient()
        path = f"projects/{project}/secrets/{secret_id or name.lower().replace('_', '-')}/versions/latest"
        value = client.access_secret_version(name=path).payload.data.decode("utf-8")
        log_event("secret.loaded", secret=name)  # name only, never the value
        return value
    except Exception as exc:
        log_event("secret.unavailable", secret=name, error=type(exc).__name__)
        return None


def approval_webhook_token() -> str | None:
    """Token for notifying the (synthetic) approver channel."""
    return get_secret("APPROVAL_WEBHOOK_TOKEN", "approval-webhook-token")
