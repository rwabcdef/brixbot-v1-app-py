"""Toy mode: app controls drive hub components directly, with no functions,
handlers or sockets in view.

The user adds app switches, buttons and percent dials, hub leds and motors,
and links each app control to one hub component. The links are the mode's
description:

    "toy": { "links": [ { "app": ["switch", "A"], "hub": ["led", "A"] } ] }

LINKABLE lists what drives what:

    switch      -> led    on: led on, off: led off
    button      -> led    press: led on, release: led off
    percentDial -> motor  change(v): v 0 = motor idle, else setPercent(v) then
                          setDirection('F') (the motor applies a percent on
                          setDirection)

sync() turns the links into ordinary items, all marked generated:
  - one socket TOY00 (app -> hub), one schema per hub target action:
    led X on, led X off, motor X percent (uint8 0 - 100);
  - per hub target, the hub functions those schemas run (led on / off: one
    command each; motor: a conditional on the percent);
  - per link, the app side: a function sending the right schema, bound to the
    app control's event(s).
Hub functions are made per target, not per link, so several controls can
share one led and the hub's function limit (24) goes further.

No Qt.
"""

from __future__ import annotations

from ..editor import templates
from ..engine.specs import APP_SPECS, HUB_SPECS
from .base import GENERATED_KEY, Mode, remove_generated

PROTOCOL = "TOY00"
LINKABLE: dict[str, tuple[str, ...]] = {"switch": ("led",), "button": ("led",), "percentDial": ("motor",)}
HUB_TARGETS = ("led", "motor")
_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

# hub command / app event ids (engine/specs.py)
_LED_ON, _LED_OFF = 1, 2
_MOTOR_SET_PERCENT, _MOTOR_SET_DIRECTION = 1, 3
_SWITCH_CHANGE, _BUTTON_PRESS, _BUTTON_RELEASE, _DIAL_CHANGE = 1, 1, 2, 1


def _key(item) -> tuple[str, str] | None:
    if isinstance(item, (list, tuple)) and len(item) == 2:
        return str(item[0]), str(item[1])
    return None


def _comps(data: dict, side: str) -> list[dict]:
    return [c for c in (data.get(side) or {}).get("components") or [] if isinstance(c, dict)]


def _find(data: dict, side: str, key: tuple[str, str]) -> dict | None:
    return next((c for c in _comps(data, side) if (str(c.get("type")), str(c.get("id"))) == key), None)


def _name(c: dict) -> str:
    return c.get("#name") or f"{c.get('type')} {c.get('id')}"


def links(data: dict) -> list[dict]:
    toy = data.get("toy")
    lst = toy.get("links") if isinstance(toy, dict) else None
    return [ln for ln in lst if isinstance(ln, dict)] if isinstance(lst, list) else []


def link_of(data: dict, app_comp: dict) -> tuple[str, str] | None:
    """The hub component (type, id) an app control drives, if linked."""
    k = (str(app_comp.get("type")), str(app_comp.get("id")))
    return next((_key(ln.get("hub")) for ln in links(data) if _key(ln.get("app")) == k), None)


def targets(data: dict, app_comp: dict) -> list[dict]:
    """The hub components this app control could drive."""
    kinds = LINKABLE.get(str(app_comp.get("type")), ())
    return [c for c in _comps(data, "hub") if c.get("type") in kinds and not c.get(GENERATED_KEY)]


def set_link(data: dict, app_key: tuple[str, str], hub_key: tuple[str, str] | None) -> None:
    """Link an app control to a hub component (None: unlink). One link per control."""
    toy = data.setdefault("toy", {})
    lst = [ln for ln in links(data) if _key(ln.get("app")) != tuple(app_key)]
    if hub_key is not None:
        lst.append({"app": list(app_key), "hub": list(hub_key)})
    toy["links"] = lst


class ToyMode(Mode):
    name = "toy"
    title = "Toy"
    description = "Link app switches, buttons and dials straight to hub leds and motors."
    panes = ("hub", "app")
    hub_types = HUB_TARGETS
    app_types = tuple(LINKABLE)
    functions = False

    # ---------------------------------------------------------------- sync
    def sync(self, data: dict) -> None:
        remove_generated(data)
        self._prune(data)
        live = [(_find(data, "app", _key(ln["app"])), _find(data, "hub", _key(ln["hub"]))) for ln in links(data)]
        if not live:
            return
        g = {GENERATED_KEY: self.name}
        sockets = data.setdefault("sockets", [])
        used = {s.get("protocol") for s in sockets if isinstance(s, dict)}
        protocol = PROTOCOL if PROTOCOL not in used else templates.free_protocol(sockets)
        schemas: list[dict] = []
        sockets.append({"protocol": protocol, **g, "#comment": "Toy mode links (app -> hub)",
                        "commonArgs": [], "schemas": schemas})
        hub_fns = data.setdefault("hub", {}).setdefault("functions", [])
        app_fns = data.setdefault("app", {}).setdefault("functions", [])

        def schema(name: str, args: list, hub_fn) -> int:
            schemas.append({"#name": name, **g,
                            "constantArgs": [{"type": "char", "value": _CHARS[len(schemas)]}],
                            "args": args,
                            "functions": [{"functionId": hub_fn,
                                           "args": [{"argsIndex": i} for i in range(len(args))] or None}]})
            return len(schemas) - 1

        def function(fns: list, fn: dict):
            fn = {"id": templates.next_function_id(fns), **fn, **g}
            fns.append(fn)
            return fn["id"]

        def send(index: int, args: list | None = None) -> dict:
            return {"type": "message", "protocol": protocol, "schema": index, "args": args or []}

        # hub side: per target, its schemas and functions
        sends: dict[tuple[str, str], dict[str, int]] = {}
        for _, hub in live:
            k = (str(hub["type"]), str(hub["id"]))
            if k in sends:
                continue
            ref = {"componentType": hub["type"], "componentId": hub["id"]}
            if hub["type"] == "led":
                on = function(hub_fns, {"#name": f"{_name(hub)} on", "type": "basic",
                                        "operationBlock": [{"type": "command", **ref, "commandId": _LED_ON}]})
                off = function(hub_fns, {"#name": f"{_name(hub)} off", "type": "basic",
                                         "operationBlock": [{"type": "command", **ref, "commandId": _LED_OFF}]})
                sends[k] = {"on": schema(f"{_name(hub)} on", [], on), "off": schema(f"{_name(hub)} off", [], off)}
            else:                                   # motor
                direction = {"type": "command", **ref, "commandId": _MOTOR_SET_DIRECTION}
                fid = function(hub_fns, {
                    "#name": f"{_name(hub)} percent", "type": "conditional",
                    "args": [{"#name": "percent", "type": "uint8"}],
                    "conditionBlock": {"conditionGroups": [
                        {"type": "if",
                         "conditions": [{"leftVar": {"argIndex": 0}, "operator": "equal", "rightFixedVal": 0}],
                         "onTrue": [{**direction, "inArgs": [{"fixedVal": {"type": "char", "value": "I"}}]}]},
                        {"type": "else",
                         "onTrue": [{"type": "command", **ref, "commandId": _MOTOR_SET_PERCENT,
                                     "inArgs": [{"argIndex": 0}]},
                                    {**direction, "inArgs": [{"fixedVal": {"type": "char", "value": "F"}}]}]},
                    ]}})
                sends[k] = {"percent": schema(f"{_name(hub)} percent",
                                              [{"#name": "percent", "type": "uint8", "maxValue": 100}], fid)}

        # app side: per link, the function(s) sending those schemas, bound to the control's events
        for app, hub in live:
            s = sends[(str(hub["type"]), str(hub["id"]))]
            label = f"{_name(app)} -> {_name(hub)}"
            if app["type"] == "switch":
                fid = function(app_fns, {
                    "#name": label, "type": "conditional", "args": [{"#name": "on", "type": "bool"}],
                    "conditionBlock": {"conditionGroups": [
                        {"type": "if", "conditions": [{"leftVar": {"argIndex": 0}, "operator": "equal",
                                                       "rightFixedVal": {"type": "bool", "value": True}}],
                         "onTrue": [send(s["on"])]},
                        {"type": "else", "onTrue": [send(s["off"])]}]}})
                self._bind(app, _SWITCH_CHANGE, fid, [{"outArgIndex": 1}])
            elif app["type"] == "button":
                on = function(app_fns, {"#name": f"{label} on", "type": "basic", "operationBlock": [send(s["on"])]})
                off = function(app_fns, {"#name": f"{label} off", "type": "basic",
                                         "operationBlock": [send(s["off"])]})
                self._bind(app, _BUTTON_PRESS, on, None)
                self._bind(app, _BUTTON_RELEASE, off, None)
            else:                                   # percentDial
                fid = function(app_fns, {"#name": label, "type": "basic",
                                         "args": [{"#name": "percent", "type": "uint8"}],
                                         "operationBlock": [send(s["percent"], [{"argIndex": 0}])]})
                self._bind(app, _DIAL_CHANGE, fid, [{"outArgIndex": 1}])

    def _bind(self, comp: dict, event_id: int, fid, args) -> None:
        events = comp.setdefault("events", [])
        ev = next((e for e in events if isinstance(e, dict) and e.get("eventId") == event_id), None)
        if ev is None:
            ev = {"eventId": event_id, GENERATED_KEY: self.name}
            events.append(ev)
        ev.setdefault("functions", []).append({"functionId": fid, "args": args, GENERATED_KEY: self.name})

    def _prune(self, data: dict) -> None:
        """Forget links whose control or target is gone, or that no longer fit (e.g. retyped)."""
        if "toy" not in data:
            return
        keep, seen = [], set()
        for ln in links(data):
            a, h = _key(ln.get("app")), _key(ln.get("hub"))
            if a is None or h is None or a in seen:
                continue
            if _find(data, "app", a) is None or _find(data, "hub", h) is None:
                continue
            if h[0] not in LINKABLE.get(a[0], ()):
                continue
            seen.add(a)
            keep.append({"app": list(a), "hub": list(h)})
        data["toy"]["links"] = keep

    # ---------------------------------------------------------------- checks
    def issues(self, data: dict) -> list[str]:
        out = []
        for side, allowed in (("app", self.app_types), ("hub", self.hub_types)):
            for c in _comps(data, side):
                if not c.get(GENERATED_KEY) and c.get("type") not in allowed:
                    out.append(f"Toy mode has no {side} {c.get('type')} ({_name(c)}); switch to Builder to use it")
        for c in _comps(data, "app"):
            if c.get("type") in LINKABLE and link_of(data, c) is None:
                out.append(f"{_name(c)} drives nothing yet: pick a hub {' / '.join(LINKABLE[c['type']])}")
        return out


assert all(t in APP_SPECS for t in LINKABLE) and all(t in HUB_SPECS for t in HUB_TARGETS)
