"""Runtime configuration, loaded from environment variables (12-factor style)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SENTINEL_DATA_DIR", "./.sentinel_data")).resolve())
    api_token: str | None = field(default_factory=lambda: os.getenv("SENTINEL_API_TOKEN") or None)
    # Public demo mode: everything is open except running code, which needs this token.
    exec_token: str | None = field(default_factory=lambda: os.getenv("SENTINEL_EXEC_TOKEN") or None)
    seed_demo: bool = field(default_factory=lambda: _bool("SENTINEL_SEED_DEMO", False))

    # Upload / ingestion limits
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("SENTINEL_MAX_UPLOAD_MB", "50")))
    max_files: int = field(default_factory=lambda: int(os.getenv("SENTINEL_MAX_FILES", "5000")))
    max_file_kb: int = field(default_factory=lambda: int(os.getenv("SENTINEL_MAX_FILE_KB", "1024")))
    allowed_git_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            h.strip() for h in os.getenv("SENTINEL_GIT_HOSTS", "github.com,gitlab.com,bitbucket.org").split(",") if h.strip()
        )
    )

    # Sandbox
    sandbox_mode: str = field(default_factory=lambda: os.getenv("SENTINEL_SANDBOX", "auto"))  # auto|docker|local
    sandbox_image: str = field(default_factory=lambda: os.getenv("SENTINEL_SANDBOX_IMAGE", "sentinelqa-sandbox:latest"))
    allow_local_sandbox: bool = field(default_factory=lambda: _bool("SENTINEL_ALLOW_LOCAL_SANDBOX", True))
    test_timeout_s: int = field(default_factory=lambda: int(os.getenv("SENTINEL_TEST_TIMEOUT", "120")))
    sandbox_memory_mb: int = field(default_factory=lambda: int(os.getenv("SENTINEL_SANDBOX_MEMORY_MB", "512")))
    sandbox_cpus: float = field(default_factory=lambda: float(os.getenv("SENTINEL_SANDBOX_CPUS", "1.0")))

    # LLM
    llm_provider: str = field(default_factory=lambda: os.getenv("SENTINEL_LLM_PROVIDER", "auto"))  # auto|anthropic|openai|ollama|offline
    llm_model: str | None = field(default_factory=lambda: os.getenv("SENTINEL_LLM_MODEL") or None)
    llm_max_functions: int = field(default_factory=lambda: int(os.getenv("SENTINEL_LLM_MAX_FUNCTIONS", "60")))
    llm_timeout_s: int = field(default_factory=lambda: int(os.getenv("SENTINEL_LLM_TIMEOUT", "60")))
    llm_max_retries: int = field(default_factory=lambda: int(os.getenv("SENTINEL_LLM_MAX_RETRIES", "4")))
    llm_rpm: float = field(default_factory=lambda: float(os.getenv("SENTINEL_LLM_RPM", "0")))  # 0 = no pacing
    llm_reasoning_effort: str | None = field(default_factory=lambda: os.getenv("SENTINEL_LLM_REASONING_EFFORT") or None)

    # Repair search
    repair_max_candidates: int = field(default_factory=lambda: int(os.getenv("SENTINEL_REPAIR_MAX_CANDIDATES", "60")))

    def ensure_dirs(self) -> None:
        for sub in ("projects", "reports"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)


settings = Settings()
