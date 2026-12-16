"""Editing modes (see base.py). MODES lists them in menu order; add new ones here."""

from __future__ import annotations

from .base import (
    DEFAULT_MODE, GENERATED_KEY, MODE_KEY, Mode, adopt_generated, is_empty, is_generated, only_components,
    remove_generated,
)
from .builder import BuilderMode
from .code import CodeMode
from .toy import ToyMode

MODES: dict[str, Mode] = {m.name: m for m in (ToyMode(), BuilderMode(), CodeMode())}


def mode_of(data: dict) -> Mode:
    """The project's mode; an unknown name falls back to Builder (nothing generated is lost)."""
    return MODES.get(data.get(MODE_KEY) or DEFAULT_MODE, MODES[DEFAULT_MODE])


def can_switch(data: dict, name: str) -> bool:
    """Builder is always reachable; another mode only from an empty project (v1), or
    one holding only components for a mode that takes them over (Code)."""
    if name not in MODES or name == mode_of(data).name:
        return False
    return name == DEFAULT_MODE or is_empty(data) or (MODES[name].from_components and only_components(data))


def switch_mode(data: dict, name: str) -> None:
    """Change the project's mode (in place; check can_switch first). Going to
    Builder keeps everything the old mode generated, as ordinary items."""
    if name == DEFAULT_MODE:
        adopt_generated(data)
        data.pop(MODE_KEY, None)
    else:
        data[MODE_KEY] = name
    MODES[name].sync(data)


__all__ = [
    "DEFAULT_MODE", "GENERATED_KEY", "MODES", "MODE_KEY", "Mode", "can_switch", "is_generated", "mode_of",
    "remove_generated", "switch_mode",
]
