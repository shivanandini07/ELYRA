"""Runtime configuration. Everything is overridable through environment variables.

No API key is required: the analytical core is fully deterministic. A language model
is only used when ELYRA_LLM_PROVIDER is set *and* the matching key is present, and the
run log always says whether a model was actually called.
"""
from __future__ import annotations

import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if (_HERE / "api.py").exists() and (_HERE / "package.json").exists():
    BACKEND_DIR = _HERE
    PROJECT_DIR = _HERE
else:
    BACKEND_DIR = _HERE.parent
    PROJECT_DIR = BACKEND_DIR.parent


def _find_dataset() -> Path:
    env = os.environ.get("ELYRA_DATASET_DIR")
    if env:
        return Path(env).expanduser().resolve()
    candidates = [
        PROJECT_DIR / "dataset",
        PROJECT_DIR.parent / "dataset",
        Path.cwd() / "dataset",
        Path.cwd().parent / "dataset",
        PROJECT_DIR.parent / "hackerrank-orchestrate-december26-main" / "dataset",
    ]
    for c in candidates:
        if (c / "marketing_requests.csv").exists():
            return c.resolve()
    return candidates[0]


DATASET_DIR: Path = _find_dataset()
OUTPUT_PATH: Path = Path(os.environ.get("ELYRA_OUTPUT_PATH", PROJECT_DIR / "output.csv"))
RUNTIME_DIR: Path = Path(os.environ.get("ELYRA_RUNTIME_DIR", PROJECT_DIR / "runtime"))
CACHE_DB: Path = RUNTIME_DIR / "elyra_cache.sqlite"

# Optional model configuration (never required).
LLM_PROVIDER = os.environ.get("ELYRA_LLM_PROVIDER", "").strip().lower()  # "", "gemini", "anthropic"
LLM_MODEL = os.environ.get("ELYRA_LLM_MODEL", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
