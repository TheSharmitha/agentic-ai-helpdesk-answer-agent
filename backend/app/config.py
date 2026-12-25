from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field


ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env", override=False)


def _env_str(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _env_int(key: str, default: int, *, min_val: int, max_val: int) -> int:
    raw = os.getenv(key, "").strip()
    try:
        val = int(raw) if raw else default
    except ValueError:
        val = default
    return max(min_val, min(val, max_val))


def _env_float(key: str, default: float, *, min_val: float, max_val: float) -> float:
    raw = os.getenv(key, "").strip()
    try:
        val = float(raw) if raw else default
    except ValueError:
        val = default
    return max(min_val, min(val, max_val))


def _env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


class Settings(BaseModel):
    app_env: str = Field(default_factory=lambda: _env_str("APP_ENV", "development"))
    app_host: str = Field(default_factory=lambda: _env_str("APP_HOST", "0.0.0.0"))
    app_port: int = Field(default_factory=lambda: _env_int("APP_PORT", 8000, min_val=1, max_val=65535))
    cors_origins: str = Field(
        default_factory=lambda: _env_str("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    )

    # Retrieval & cost-optimization settings
    min_match_threshold: float = Field(
        default_factory=lambda: _env_float("MIN_MATCH_THRESHOLD", 0.30, min_val=0.0, max_val=1.0)
    )
    top_k_docs: int = Field(
        default_factory=lambda: _env_int("TOP_K_DOCS", 3, min_val=1, max_val=3)
    )
    max_history_messages: int = Field(
        default_factory=lambda: _env_int("MAX_HISTORY_MESSAGES", 10, min_val=1, max_val=10)
    )
    max_output_tokens: int = Field(
        default_factory=lambda: _env_int("MAX_OUTPUT_TOKENS", 200, min_val=32, max_val=200)
    )

    # Supabase credentials (server-side only; never expose service role key to frontend)
    supabase_url: str = Field(default_factory=lambda: _env_str("SUPABASE_URL"))
    supabase_service_role_key: str = Field(default_factory=lambda: _env_str("SUPABASE_SERVICE_ROLE_KEY"))

    # Cloudflare Workers AI credentials
    cloudflare_account_id: str = Field(default_factory=lambda: _env_str("CLOUDFLARE_ACCOUNT_ID"))
    cloudflare_api_token: str = Field(default_factory=lambda: _env_str("CLOUDFLARE_API_TOKEN"))
    cloudflare_ai_model: str = Field(
        default_factory=lambda: _env_str("CLOUDFLARE_AI_MODEL", "@cf/zai-org/glm-4.7-flash")
    )
    cloudflare_ai_timeout_seconds: float = Field(
        default_factory=lambda: _env_float("CLOUDFLARE_AI_TIMEOUT_SECONDS", 45.0, min_val=1.0, max_val=120.0)
    )
    cloudflare_ai_enable_thinking: bool = Field(
        default_factory=lambda: _env_bool("CLOUDFLARE_AI_ENABLE_THINKING", False)
    )

    require_external_services: bool = Field(
        default_factory=lambda: _env_bool("REQUIRE_EXTERNAL_SERVICES", False)
    )
    # Local fallback is only permitted when explicitly enabled in development and credentials are absent.
    allow_local_fallback: bool = Field(
        default_factory=lambda: _env_bool(
            "ALLOW_LOCAL_FALLBACK",
            _env_str("APP_ENV", "development").lower() == "development"
            and not _env_bool("REQUIRE_EXTERNAL_SERVICES", False),
        )
    )

    @property
    def is_development(self) -> bool:
        return self.app_env.strip().lower() == "development"

    @property
    def can_use_local_fallback(self) -> bool:
        return self.is_development and self.allow_local_fallback and not self.require_external_services

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url.strip() and self.supabase_service_role_key.strip())

    @property
    def has_cloudflare(self) -> bool:
        return bool(self.cloudflare_account_id.strip() and self.cloudflare_api_token.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
