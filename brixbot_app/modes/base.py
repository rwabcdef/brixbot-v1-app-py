"""Editing modes: what a project's user sees and edits, and what is generated.

A project's top-level "mode" names its mode ("builder" when missing). Every
mode ends in the same thing: an ordinary project (hub, sockets, app) that
verify, generate, load and run handle as always. A mode other than Builder
keeps its own description under the key of its name (e.g. "toy": {...}),
and its sync() regenerates, inside the project data, the items that
description implies. Those items carry GENERATED_KEY (a comment key, so the
hub never sees it): the mode owns them, the editor shows them read-only.

Document.apply() runs sync() after every change, in the same undo step, so
the generated items always match. A new mode is one module with a Mode
subclass, registered in modes/__init__.py.

No Qt.
"""

from __future__ import annotations

from typing import Iterator

GENERATED_KEY = "#generated"
MODE_KEY = "mode"
DEFAULT_MODE = "builder"
PANES = ("hub", "link", "app")


class Mode:
    name = ""
    title = ""
    description = ""
    panes: tuple[str, ...] = PANES          # columns shown in the editor
    hub_types: tuple[str, ...] | None = None    # hub component types offered (None: all)
    app_types: tuple[str, ...] | None = None    # app component types offered (None: all)
    functions = True                        # user functions (and their Add entries) shown
    sockets = True                          # sockets added in the editor (Link column Add)
    from_components = False                 # can be chosen for a project holding only components

    def sync(self, data: dict) -> None:
        """Regenerate this mode's generated items from its description (in place)."""

    def issues(self, data: dict) -> list[str]:
        """Problems in the mode's own description (shown with verify's errors)."""
        return []

    def allows(self, side: str, ctype: str) -> bool:
        types = self.hub_types if side == "hub" else self.app_types
        return types is None or ctype in types


def is_generated(item) -> bool:
    return isinstance(item, dict) and bool(item.get(GENERATED_KEY))


def _item_lists(data: dict) -> Iterator[list]:
    for side in ("hub", "app"):
        part = data.get(side)
        if isinstance(part, dict):
            for key in ("components", "functions", "globals"):
                if isinstance(part.get(key), list):
                    yield part[key]
    if isinstance(data.get("sockets"), list):
        yield data["sockets"]


def remove_generated(data: dict) -> None:
    """Drop every generated item (a mode's sync() starts here): whole items, schemas,
    and event entries / bindings a mode added to the user's own components."""
    for items in _item_lists(data):
        items[:] = [it for it in items if not is_generated(it)]
    for s in data.get("sockets") or []:
        if isinstance(s, dict) and isinstance(s.get("schemas"), list):
            s["schemas"][:] = [sc for sc in s["schemas"] if not is_generated(sc)]
    for side in ("hub", "app"):
        for c in (data.get(side) or {}).get("components") or []:
            if not isinstance(c, dict) or not isinstance(c.get("events"), list):
                continue
            events = [e for e in c["events"] if not is_generated(e)]
            for e in events:
                if isinstance(e, dict) and isinstance(e.get("functions"), list):
                    e["functions"][:] = [b for b in e["functions"] if not is_generated(b)]
            if events:
                c["events"] = events
            else:
                c.pop("events")


def adopt_generated(data: dict) -> None:
    """Make every generated item an ordinary one (when switching to Builder)."""
    def walk(o):
        if isinstance(o, dict):
            o.pop(GENERATED_KEY, None)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for key in ("hub", "app", "sockets"):
        walk(data.get(key))


def only_components(data: dict) -> bool:
    """Components, but no functions, globals or sockets."""
    for side in ("hub", "app"):
        part = data.get(side) or {}
        if part.get("functions") or part.get("globals"):
            return False
    return not data.get("sockets")


def is_empty(data: dict) -> bool:
    """No components, functions or sockets: any mode can start from here."""
    for side in ("hub", "app"):
        part = data.get(side) or {}
        if part.get("components") or part.get("functions"):
            return False
    return not data.get("sockets")
