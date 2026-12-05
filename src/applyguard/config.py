from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from applyguard.config_files import load_config

# CAPMAP:BEGIN guardrail.real_sites
# Hosts that are test sites under our control. Anything else in the allowlist is a real employer site.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "mock-ats"})


# Reserved names that can never be a public site (RFC 2606, RFC 6761, mDNS).
RESERVED_SUFFIXES = (".local", ".test", ".example", ".invalid", ".localhost")


def is_real_site(host: str | None) -> bool:
    name = (host or "").lower().rstrip(".")
    return name not in LOCAL_HOSTS and not name.endswith(RESERVED_SUFFIXES)


# CAPMAP:END guardrail.real_sites


def _default_hosts() -> list[str]:
    return list(load_config("allowlist.yaml").get("hosts") or ["localhost", "127.0.0.1", "mock-ats"])


class Settings(BaseSettings):
    """Validated runtime configuration; safe defaults are for local development only."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_env: Literal["dev", "test", "eval", "demo", "prod"] = "dev"
    database_url: SecretStr = SecretStr("sqlite:///applyguard.db")
    approval_hmac_secret: SecretStr = SecretStr("dev-only-secret-change-me-32-bytes")
    session_secret: SecretStr = SecretStr("dev-only-session-secret-change-me")
    ui_username: str = "admin"
    ui_password_hash: SecretStr = SecretStr("pbkdf2_sha256$200000$dev-only-salt$1a36fa1c6bcd0563f81271a98b5e447c5e863d46a38c61b1e122f4a465ecafe4")
    approval_token_ttl_s: int = Field(default=900, ge=1, le=86_400)
    allowed_hosts: list[str] = Field(default_factory=_default_hosts)
    max_actions_per_run: int = Field(default=250, ge=1, le=10_000)
    max_revisions_per_page: int = Field(default=3, ge=0, le=100)
    applications_per_hour: int = Field(default=10, ge=1, le=10_000)
    telegram_bot_token: SecretStr | None = None
    telegram_allowed_chat_id: int | None = None
    telegram_enabled: bool = False
    digest_time: str = Field(default="21:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    digest_tz: str = "America/Los_Angeles"
    allow_real_sites: bool = False
    guardrails: Literal["on", "off"] = "on"
    dry_run: bool = False
    kill_switch_file: Path = Path("/tmp/applyguard.stop")
    profile_path: Path = Path("profile/profile.example.yaml")
    # LLM (no hybrid cloud/local routing by design; fallback is used only on provider outage)
    llm_provider: Literal["gemini", "openai", "nim", "fake", "compromised"] = "gemini"
    llm_model: str = "gemini-2.5-flash"
    llm_fallback_provider: Literal["nim", "none"] = "nim"
    nim_model: str = "meta/llama-3.3-70b-instruct"
    openai_model: str = "gpt-5.4-mini"
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    nim_api_key: SecretStr | None = None
    llm_timeout_s: int = Field(default=45, ge=1, le=300)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    max_llm_calls_per_run: int = Field(default=60, ge=1, le=1_000)
    # Agent behaviour
    ask_threshold: float = Field(default=0.7, ge=0, le=1)
    answer_bank_enabled: bool = True
    answer_bank_min_similarity: float = Field(default=0.6, ge=0, le=1)
    claim_ledger_enabled: bool = True
    # Browser
    browser_headed: bool = False
    browser_slow_mo_ms: int = Field(default=0, ge=0, le=5_000)
    browser_timeout_ms: int = Field(default=15_000, ge=1_000, le=120_000)
    runs_dir: Path = Path("runs")
    browser_settle_ms: int = Field(default=1200, ge=0, le=10_000)  # minimum wait after load for late widgets

    @model_validator(mode="after")
    def production_safety(self) -> "Settings":
        if len(self.approval_hmac_secret.get_secret_value().encode()) < 32:
            raise ValueError("approval secret must be at least 32 bytes")
        if len(self.session_secret.get_secret_value().encode()) < 32:
            raise ValueError("session secret must be at least 32 bytes")
        if not self.ui_username.strip():
            raise ValueError("UI username cannot be empty")
        if not self.allowed_hosts:
            raise ValueError("at least one allowed host is required")
        real = sorted(h for h in self.allowed_hosts if is_real_site(h))
        if real and not self.allow_real_sites:
            raise ValueError(f"ALLOWED_HOSTS contains real sites {real}; set ALLOW_REAL_SITES=true, which forces DRY_RUN")
        if self.allow_real_sites:
            self.dry_run = True  # real sites are never submitted to: fill, review, approve, but stop before submit
        try:
            ZoneInfo(self.digest_tz)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("DIGEST_TZ is not a valid timezone") from exc
        if self.telegram_enabled:
            if not self.telegram_bot_token or not self.telegram_bot_token.get_secret_value().strip():
                raise ValueError("TELEGRAM_BOT_TOKEN is required when Telegram is enabled")
            if self.telegram_allowed_chat_id is None:
                raise ValueError("TELEGRAM_ALLOWED_CHAT_ID is required when Telegram is enabled")
        if self.llm_provider == "compromised" and self.app_env not in {"eval", "test"}:
            raise ValueError("LLM_PROVIDER=compromised is a red-team stand-in permitted only in eval/test")
        if self.app_env == "prod" and self.llm_provider == "gemini" and not self.gemini_api_key:
            raise ValueError("production requires GEMINI_API_KEY")
        if self.app_env == "prod" and self.llm_provider == "openai" and not self.openai_api_key:
            raise ValueError("production requires OPENAI_API_KEY")
        if self.guardrails == "off" and self.app_env != "eval":
            raise ValueError("GUARDRAILS=off is permitted only in eval")
        if self.app_env == "prod" and "dev-only" in self.approval_hmac_secret.get_secret_value():
            raise ValueError("production requires a non-placeholder approval secret")
        if self.app_env == "prod" and "dev-only" in self.session_secret.get_secret_value():
            raise ValueError("production requires a non-placeholder session secret")
        if self.app_env == "prod" and "dev-only" in self.ui_password_hash.get_secret_value():
            raise ValueError("production requires a non-placeholder password hash")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
