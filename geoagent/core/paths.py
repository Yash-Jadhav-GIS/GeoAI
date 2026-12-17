"""Resolve writable home/data paths for source checkouts and installed copies."""

from __future__ import annotations

import os
from pathlib import Path


def source_root() -> Path:
    """Project root when running from a source checkout."""
    return Path(__file__).resolve().parents[2]


def is_source_checkout() -> bool:
    root = source_root()
    return (root / "requirements.txt").is_file() and (root / "frontend").is_dir()


def home_dir() -> Path:
    """Writable home for config, databases and exports."""
    override = os.getenv("GEOAGENT_HOME")
    if override:
        path = Path(override).expanduser()
    elif is_source_checkout():
        path = source_root()
    else:
        path = Path.home() / ".geoagent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    """User config always lives outside the source tree (overridable for tests)."""
    override = os.getenv("GEOAGENT_CONFIG_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".geoagent" / "config.toml"
