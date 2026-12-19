"""Config + paths. Session, index and config live OUTSIDE the repo, in TGVAULT_HOME."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

MAX_CHUNK_MIB = 1900  # free-account cap is 2000 MiB per file (4000 parts x 512 KiB); keep headroom


def home_dir() -> Path:
    return Path(os.environ.get("TGVAULT_HOME") or Path.home() / ".tgvault")


@dataclass(frozen=True)
class Config:
    api_id: int
    api_hash: str
    vault_name: str = "tgvault"
    chunk_mib: int = 64
    workers: int = 3
    gc_grace_hours: int = 24

    @property
    def chunk_size(self) -> int:
        return self.chunk_mib * 1024 * 1024


def load_config(home: Path) -> Config:
    path = home / "config.toml"
    if not path.exists():
        raise SystemExit(f"missing {path} (see the Setup section of the guide)")
    with path.open("rb") as f:
        cfg = Config(**tomllib.load(f))
    if not 1 <= cfg.chunk_mib <= MAX_CHUNK_MIB:
        raise SystemExit(f"chunk_mib must be between 1 and {MAX_CHUNK_MIB}")
    if not 1 <= cfg.workers <= 8:
        raise SystemExit("workers must be between 1 and 8")
    return cfg
