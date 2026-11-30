"""Load the YAML policy files in `configs/` with fail-closed built-in defaults."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


def config_dir() -> Path:
    override = os.environ.get("APPLYGUARD_CONFIG_DIR")
    if override:
        return Path(override)
    for candidate in (Path.cwd() / "configs", Path(__file__).resolve().parents[2] / "configs"):
        if candidate.is_dir():
            return candidate
    return Path.cwd() / "configs"


@lru_cache
def load_config(name: str) -> dict[str, Any]:
    """Return the parsed YAML file, or {} when it is absent (callers merge with safe defaults)."""
    path = config_dir() / name
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{name} must contain a mapping")
    return data
