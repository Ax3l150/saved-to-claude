"""Remembers which videos were already handed to Claude."""

from __future__ import annotations

import json

from .config import data_dir


def _path():
    return data_dir() / "done.json"


def load_done() -> set[str]:
    p = _path()
    if not p.exists():
        return set()
    try:
        return set(json.loads(p.read_text(encoding="utf-8")))
    except json.JSONDecodeError:
        return set()


def mark_done(keys: list[str]) -> set[str]:
    done = load_done() | set(keys)
    _path().write_text(json.dumps(sorted(done), indent=2), encoding="utf-8")
    return done
