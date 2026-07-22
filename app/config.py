"""Application configuration loaded from environment variables / .env.

Single source of configuration truth for the whole app - every module reads
settings via `get_settings()` rather than reading os.environ directly.
"""

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# This application uses temperature=0 for the compliance classifier because
# deterministic, evidence-bound structured output is a business requirement
# here (not open-ended generation).


class Settings(BaseSettings):
    """Typed application settings, populated from the environment or a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Service ---
    app_env: str = Field(default="development")
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = Field(default="INFO")

    # --- LLM provider ---
    # Groq is preferred for faster report generation. Anthropic and Gemini
    # remain supported fallbacks for deployments that configure those keys.
    groq_api_key: str | None = Field(default=None)
    groq_model: str = Field(default="openai/gpt-oss-120b")
    groq_temperature: float = Field(default=0, ge=0, le=2)
    groq_max_tokens: int = Field(default=1024, ge=256, le=65536)
    groq_timeout_seconds: int = Field(default=180, ge=1, le=600)
    groq_max_retries: int = Field(default=0, ge=0, le=10)
    groq_service_tier: str | None = Field(default=None)

    anthropic_api_key: str | None = Field(default=None)
    anthropic_model: str = Field(default="claude-sonnet-4-6")
    anthropic_temperature: float = Field(default=0, ge=0, le=2)
    anthropic_max_tokens: int = Field(default=8192, ge=256, le=65536)
    anthropic_timeout_seconds: int = Field(default=180, ge=1, le=600)
    anthropic_max_retries: int = Field(default=3, ge=0, le=10)

    # --- Gemini model ---
    google_api_key: str | None = Field(default=None)
    gemini_model: str = Field(default="gemini-3.1-flash-lite")
    gemini_temperature: float = Field(default=0, ge=0, le=2)
    gemini_max_tokens: int = Field(default=8192, ge=256, le=65536)
    gemini_timeout_seconds: int = Field(default=180, ge=1, le=600)
    gemini_max_retries: int = Field(default=0, ge=0, le=10)

    # --- Uploads / jobs ---
    max_upload_mb: int = Field(default=50, ge=1, le=500)
    job_retention_days: int = Field(default=30, ge=1, le=3650)

    # --- Retrieval ---
    retrieval_top_k: int = Field(default=10, ge=1, le=50)
    retrieval_min_score: float | None = Field(default=None)
    require_evidence_for_yes: bool = Field(default=True)

    # --- LLM quota pacing ---
    llm_min_seconds_between_calls: float = Field(default=2.1, ge=0, le=120)
    llm_quota_max_attempts: int = Field(default=3, ge=1, le=10)
    llm_decomposition_enabled: bool = Field(default=True)
    llm_comment_synthesis_enabled: bool = Field(default=True)
    llm_summary_synthesis_enabled: bool = Field(default=True)

    # --- Paths ---
    knowledge_dir: Path = Field(default=Path("private_assets/knowledge"))
    template_path: Path = Field(default=Path("private_assets/templates/Ethiopia tender.xlsx"))
    approved_facts_dir: Path = Field(default=Path("private_assets/approved_facts"))
    reference_inputs_dir: Path = Field(default=Path("private_assets/reference_inputs"))
    data_dir: Path = Field(default=Path("data"))
    output_dir: Path = Field(default=Path("outputs"))

    # --- PDF export ---
    pdf_paper_size: str = Field(default="A4")
    pdf_orientation: str = Field(default="landscape")
    pdf_fit_to_width: int = Field(default=1, ge=1, le=1)

    # --- Security ---
    admin_token: str | None = Field(default=None)
    langgraph_aes_key: str | None = Field(default=None)

    @field_validator("pdf_orientation")
    @classmethod
    def _validate_orientation(cls, value: str) -> str:
        value = value.lower()
        if value not in ("landscape", "portrait"):
            raise ValueError("pdf_orientation must be 'landscape' or 'portrait'")
        return value

    @property
    def has_api_key(self) -> bool:
        return bool(
            (self.groq_api_key and self.groq_api_key.strip())
            or (self.anthropic_api_key and self.anthropic_api_key.strip())
            or (self.google_api_key and self.google_api_key.strip())
        )

    @property
    def llm_provider(self) -> str | None:
        if self.groq_api_key and self.groq_api_key.strip():
            return "groq"
        if self.anthropic_api_key and self.anthropic_api_key.strip():
            return "anthropic"
        if self.google_api_key and self.google_api_key.strip():
            return "gemini"
        return None

    @property
    def llm_model_name(self) -> str:
        if self.llm_provider == "groq":
            return self.groq_model
        if self.llm_provider == "anthropic":
            return self.anthropic_model
        return self.gemini_model

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "compliance.db"

    @property
    def fastembed_cache_dir(self) -> Path:
        return self.data_dir / "fastembed_cache"

    def ensure_directories(self) -> None:
        """Create the writable runtime directories this app owns (not private_assets, which is read-only)."""
        for directory in (self.data_dir, self.output_dir, self.fastembed_cache_dir):
            directory.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Build settings from the environment.

    Raises RuntimeError immediately if running in production without an API key,
    so misconfiguration fails at startup rather than on the first request.
    """
    settings = Settings()
    if settings.app_env == "production" and not settings.has_api_key:
        raise RuntimeError(
            "An LLM API key is required when APP_ENV=production. "
            "Set GROQ_API_KEY, ANTHROPIC_API_KEY, or GOOGLE_API_KEY in the environment or in a .env file."
        )
    return settings
