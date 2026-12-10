"""Test isolation: no real secrets, whatever test imports a process entry point."""

import os

from worker import secrets_loader
from worker.config import Settings

# load_github_secrets() returns early when this path does not exist.
secrets_loader.VAULT_LOADER = ""
# A developer's local settings file or exported keys must not reach a test either.
Settings.model_config["env_file"] = None
for name in list(os.environ):
    if name.upper().endswith(("_API_KEY", "_BOT_TOKEN")) or name.upper().startswith("SUPABASE_"):
        del os.environ[name]
