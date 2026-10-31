"""Worker-wide runtime settings, loaded from environment / .env.worker."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env.worker", extra="ignore")

    data_mode: Literal["mock", "live"] = "mock"

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:9b"

    supabase_url: str | None = None
    supabase_service_role_key: str | None = None

    g2b_api_key: str | None = None
    g2b_award_api_key: str | None = None
    bizinfo_api_key: str | None = None
    kstartup_api_key: str | None = None

    # match_job's local copy of its inputs and stored scores (repositories/match_cache.py).
    # Absolute by default so a manual run from another directory shares the PM2 one.
    match_cache_path: str = str(_REPO_ROOT / ".worker-state" / "match_cache.sqlite3")

    telegram_bot_token: str | None = None
    # Watch 다이제스트가 "그 외 N건" 안내에 붙이는 웹 주소. 배포 주소는 환경마다 다르고
    # 바뀔 수 있어서 코드에 박지 않는다 - 비어 있으면 링크 없이 문구만 나간다.
    web_base_url: str | None = None

    feature_challenge: bool = True
    challenge_collection_enabled: bool = True
    challenge_collection_cron: str = "0 */6 * * *"
    challenge_request_timeout: float = 15.0
    challenge_max_retries: int = 3
    challenge_ai_analysis_enabled: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
