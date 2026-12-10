"""User configuration, stored in ~/.saved-to-claude/config.json.

Environment variables override the file, so the config can also live entirely
in the MCP client's server definition (the "env" block).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


def _env(name: str) -> str | None:
    """Env value, ignoring blanks and unfilled ${...} placeholders from the extension settings."""
    v = (os.environ.get(name) or "").strip()
    return None if not v or v.startswith("${") else v


def data_dir() -> Path:
    d = Path(_env("STC_DATA_DIR") or Path.home() / ".saved-to-claude")
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_path() -> Path:
    return data_dir() / "config.json"


@dataclass
class Config:
    # platform -> collection URL, e.g. {"tiktok": "https://www.tiktok.com/@me/collection/claude-123"}
    collections: dict[str, str] = field(default_factory=dict)
    # Browser to read login cookies from: firefox, chrome, edge, brave, safari...
    cookies_browser: str | None = None
    # Or a Netscape-format cookies.txt exported from the browser.
    cookies_file: str | None = None
    # Frame sampling: one frame every N seconds, but never more than max_frames.
    frame_interval: float = 2.0
    max_frames: int = 16
    frame_width: int = 512
    # Transcription (faster-whisper, runs offline on CPU).
    transcribe: bool = True
    whisper_model: str = "base"
    # Keep the downloaded .mp4 after frames/transcript are extracted.
    keep_video: bool = True

    def public(self) -> dict:
        return asdict(self)


_ENV = {
    "STC_COOKIES_BROWSER": "cookies_browser",
    "STC_COOKIES_FILE": "cookies_file",
    "STC_WHISPER_MODEL": "whisper_model",
}


def load() -> Config:
    raw: dict = {}
    p = config_path()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raw = {}
    known = Config.__dataclass_fields__
    cfg = Config(**{k: v for k, v in raw.items() if k in known})

    for env, attr in _ENV.items():
        if v := _env(env):
            setattr(cfg, attr, v)
    for platform in ("tiktok", "instagram"):
        if v := _env(f"STC_{platform.upper()}_COLLECTION"):
            cfg.collections[platform] = v
    if v := _env("STC_TRANSCRIBE"):
        cfg.transcribe = v.lower() not in ("0", "false", "no")
    return cfg


def save(cfg: Config) -> None:
    config_path().write_text(json.dumps(cfg.public(), indent=2), encoding="utf-8")
