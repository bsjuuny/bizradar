"""Tests must never read the developer machine's real secrets.

Importing worker.scheduler.main loads the shared vault at module level; conftest.py
disables the loader, and the settings' local file source, before any test module is
imported.
"""

import os

from worker import secrets_loader
from worker.config import Settings


def test_vault_loader_is_disabled_under_pytest():
    assert secrets_loader.VAULT_LOADER == ""


def test_loading_secrets_leaves_the_environment_alone():
    assert secrets_loader.VAULT_LOADER == ""  # do not call the loader if this regressed
    before = dict(os.environ)

    secrets_loader.load_github_secrets()

    assert dict(os.environ) == before


def test_settings_have_no_local_file_source_under_pytest():
    assert Settings.model_config.get("env_file") is None
