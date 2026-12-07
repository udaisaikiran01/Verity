from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _optional_int(name: str) -> int | None:
    value = os.getenv(name)
    return int(value) if value else None


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_seed: int = int(os.getenv("VERITY_DATA_SEED", "20261206"))
    db_path: Path = Path(os.getenv("VERITY_DB_PATH", "data/verity.db"))
    data_dir: Path = Path(os.getenv("VERITY_DATA_DIR", "data/generated"))
    groq_api_key: str | None = os.getenv("GROQ_API_KEY")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    llm_max_iterations: int = int(os.getenv("VERITY_LLM_MAX_ITERATIONS", "5"))
    llm_max_tokens: int | None = _optional_int("VERITY_LLM_MAX_TOKENS")
    llm_temperature: float = float(os.getenv("VERITY_LLM_TEMPERATURE", "0"))
    execution_mode: str = os.getenv("VERITY_EXECUTION_MODE", "DRY_RUN")
    live_execution_enabled: bool = _env_bool("VERITY_LIVE_EXECUTION_ENABLED", False)
    execution_connector: str = os.getenv("VERITY_EXECUTION_CONNECTOR", "synthetic_erp")
    autonomous_execution_enabled: bool = _env_bool("VERITY_AUTONOMOUS_EXECUTION_ENABLED", False)
    execution_review_required: bool = _env_bool("VERITY_EXECUTION_REVIEW_REQUIRED", True)
    autonomous_min_confidence: str = os.getenv("VERITY_AUTONOMOUS_MIN_CONFIDENCE", "high")
    autonomous_allowed_actions: tuple[str, ...] = tuple(item.strip() for item in os.getenv("VERITY_AUTONOMOUS_ALLOWED_ACTIONS", "").split(",") if item.strip())
    execution_plan_max_tokens: int = int(os.getenv("VERITY_EXECUTION_PLAN_MAX_TOKENS", "800"))


settings = Settings()
