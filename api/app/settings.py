"""Typed settings, read from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]
AiMode = Literal["live", "record", "replay", "fake"]

MIN_SECRET_LENGTH = 32
EXAMPLE_VALUE = "local-only-"  # how every secret in .env.example starts
REPOSITORY = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,  # "GEMINI_API_KEY=" means that there is no key
        extra="ignore",
        hide_input_in_errors=True,
    )

    environment: Environment = "development"
    database_url: SecretStr = SecretStr("")
    # Only for migrations and seeding. The running service never has it.
    database_owner_url: SecretStr | None = None
    redis_url: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")
    storage_dir: Path = Path("storage")

    # Addresses the web app is opened at, separated by commas. Writes from others are refused.
    web_origin: str = "http://localhost:3000,http://127.0.0.1:3000"
    # How many of our own proxies add to X-Forwarded-For. 0 means ignore that header.
    trusted_proxy_hops: int = 0

    ai_mode: AiMode = "fake"
    gemini_api_key: SecretStr | None = None
    voyage_api_key: SecretStr | None = None
    rerank_candidates: int = 15
    language_model: str = "gemini-3.5-flash-lite"
    embedding_model: str = "gemini-embedding-2"
    embedding_dimensions: int = 768
    rerank_model: str = "rerank-3"
    # Requests a minute. Set these from the limits shown in each provider's account.
    gemini_rpm: int = 10
    gemini_embedding_rpm: int = 60
    voyage_rpm: int = 3
    # A person waiting for an answer should not sit through long pauses. Batch runs raise this.
    pacing_max_wait_seconds: float = 4
    recordings_dir: Path = REPOSITORY / "evals" / "recordings"
    eval_results_dir: Path = REPOSITORY / "evals" / "results"
    sample_data_dir: Path = REPOSITORY / "sample-data" / "out"

    @model_validator(mode="after")
    def production_is_complete(self) -> Self:
        """Refuse to start in production with anything missing or fake."""
        if self.environment != "production":
            return self
        problems = []
        if len(self.session_secret.get_secret_value()) < MIN_SECRET_LENGTH:
            problems.append(f"SESSION_SECRET must be at least {MIN_SECRET_LENGTH} characters")
        if not self.database_url.get_secret_value():
            problems.append("DATABASE_URL is required")
        for name in ("session_secret", "database_url"):
            if EXAMPLE_VALUE in getattr(self, name).get_secret_value():
                problems.append(f"{name.upper()} is the public example. Make your own")
        if self.gemini_api_key is None:
            problems.append("GEMINI_API_KEY is required")
        if not self.redis_url.get_secret_value():
            problems.append("REDIS_URL is required")
        if not all(origin.startswith("https://") for origin in self.allowed_origins):
            problems.append("WEB_ORIGIN must be https")
        if self.ai_mode != "live":
            problems.append("AI_MODE must be live")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(origin.strip() for origin in self.web_origin.split(","))

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
