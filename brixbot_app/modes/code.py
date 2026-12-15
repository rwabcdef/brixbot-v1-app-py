"""Code mode: components are picked in the columns; behaviour is a Python file.

The user's program (see brixbot_app/code_api.py) is a class deriving from
brixbot.Program:

    class Robot(Program):
        def on_app_percentDialA_change(self, value):
            self.hub.motorA.set_percent(value)
        def on_hub_buttonA_press(self):
            self.app.indicatorA.on()

Names: a component is <type><id> (motorA, percentDialA); a command is its
spec name in snake_case (setPercent -> set_percent); a handler is
on_<side>_<component>_<event in snake_case>. An event's "id" value is not
passed (the handler knows its component).

The hub only does what its config says, so the app generates proxies for
what the code uses:
  - CODE0 (app -> hub): one schema per hub command the code calls, its args
    the command's in-args, bound to a hub function running that command;
  - CODE1 (hub -> app): one schema per hub event the code handles; a hub
    function bound to the event sends it, with the event's values.
Only what the code uses is generated, which keeps within the hub's limits
(24 functions, 12 event listeners). The mode's description is

    "code": { "file": "robot.py",
              "uses": { "commands": [["motor", "A", "setPercent"], ...],
                        "events":   [["button", "A", "press"], ...] } }

"uses" comes from scan() of the file (the GUI rescans it when it changes);
sync() reads only "uses", so it stays a pure function of the project data.
Each generated schema carries "#code": [type, id, command or event], which
the runtime (code_runtime.py) uses to find it.

No Qt.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from ..editor import templates
from ..editor.controls import arg_type
from ..engine.specs import APP_SPECS, HUB_SPECS, NONE, VARIADIC, ComponentSpec
from ..engine.variable import TYPE_NAMES
from .base import GENERATED_KEY, Mode, remove_generated

TO_HUB = "CODE0"
TO_APP = "CODE1"
MARK = "#code"
_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz"


# ------------------------------------------------------------------ names
def snake(name: str) -> str:
    """setPercent -> set_percent, longPress -> long_press, on -> on."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def comp_name(c: dict) -> str:
    """A component's name in code: <type><id>, e.g. motorA."""
    return f"{c.get('type')}{c.get('id')}"


def handler_name(side: str, c: dict, event: str) -> str:
    return f"on_{side}_{comp_name(c)}_{snake(event)}"


def event_args(spec_event) -> list[tuple[int, str]]:
    """(out index, name) of the values a handler gets: the event's outs except its id."""
    return [(i, n) for i, n in enumerate(spec_event.out_names) if n != "id"]


def specs(side: str) -> dict[str, ComponentSpec]:
    return HUB_SPECS if side == "hub" else APP_SPECS


def _comps(data: dict, side: str) -> list[dict]:
    return [c for c in (data.get(side) or {}).get("components") or []
            if isinstance(c, dict) and not c.get(GENERATED_KEY)]


def find(data: dict, side: str, name: str) -> dict | None:
    return next((c for c in _comps(data, side) if comp_name(c) == name), None)


# ------------------------------------------------------------------ scan
@dataclass
class Uses:
    commands: list[list[str]] = field(default_factory=list)     # [type, id, command]
    events: list[list[str]] = field(default_factory=list)       # [type, id, event]
    problems: list[str] = field(default_factory=list)           # "line n: ..."

    def as_json(self) -> dict:
        return {"commands": self.commands, "events": self.events}


def scan(source: str, data: dict) -> Uses:
    """What the program uses of the hub: self.hub.<comp>.<command>(...) calls and
    on_hub_<comp>_<event> handlers (not empty ones), checked against the hub components."""
    uses = Uses()
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        uses.problems.append(f"line {exc.lineno}: {exc.msg}")
        return uses
    hub = {comp_name(c): c for c in _comps(data, "hub")}
    for node in ast.walk(tree):
        # self.hub.<comp>.<command>(...)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            comp = node.func.value
            if (isinstance(comp, ast.Attribute) and isinstance(comp.value, ast.Attribute)
                    and comp.value.attr == "hub" and isinstance(comp.value.value, ast.Name)
                    and comp.value.value.id == "self"):
                c = hub.get(comp.attr)
                if c is None:
                    uses.problems.append(f"line {node.lineno}: no hub component {comp.attr}")
                    continue
                cmd = next((k for k in HUB_SPECS[c["type"]].commands if snake(k.name) == node.func.attr), None)
                if cmd is None:
                    uses.problems.append(f"line {node.lineno}: hub {comp.attr} has no command {node.func.attr}")
                elif cmd.ret_type != NONE:
                    uses.problems.append(f"line {node.lineno}: hub {comp.attr}.{node.func.attr}() returns a value, "
                                         "which code cannot read from the hub yet")
                else:
                    entry = [c["type"], str(c["id"]), cmd.name]
                    if entry not in uses.commands:
                        uses.commands.append(entry)
        # def on_hub_<comp>_<event>(self, ...), unless still empty (a stub's "pass")
        elif isinstance(node, ast.FunctionDef) and node.name.startswith("on_hub_") and not _empty(node):
            rest = node.name[len("on_hub_"):]
            match = None
            for name, c in hub.items():
                for ev in HUB_SPECS[c["type"]].events:
                    if rest == f"{name}_{snake(ev.name)}":
                        match = [c["type"], str(c["id"]), ev.name]
            if match is None:
                uses.problems.append(f"line {node.lineno}: {node.name} matches no hub component event")
            elif match not in uses.events:
                uses.events.append(match)
    return uses


def _empty(fn: ast.FunctionDef) -> bool:
    """Only pass / ... / a docstring: a handler not written yet. The hub forwards
    an event only for a handler that does something (each costs hub functions)."""
    return all(isinstance(st, ast.Pass) or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant))
               for st in fn.body)


# ------------------------------------------------------------------ stub
def stub(data: dict, source: str | None = None, class_name: str = "Robot") -> str:
    """A program with an empty handler for every event of every component. With the
    current source, only the missing handlers are added (at the end of its class);
    nothing written is changed."""
    wanted: list[tuple[str, str]] = []                  # (method name, its def text)
    for side in ("hub", "app"):
        for c in _comps(data, side):
            spec = specs(side).get(c.get("type"))
            for ev in spec.events if spec else ():
                args = "".join(f", {n}" for _, n in event_args(ev))
                name = handler_name(side, c, ev.name)
                wanted.append((name, f"    def {name}(self{args}):\n        pass\n"))
    if source is None:
        lines = ['"""BrixBot program (Code mode). Handlers run on the app; keep them short."""',
                 "", "from brixbot import Program", "", "", f"class {class_name}(Program):",
                 "    def on_start(self):\n        pass\n", "    def on_stop(self):\n        pass\n"]
        lines += [text for _, text in wanted]
        return "\n".join(lines).rstrip() + "\n" + _reference(data)
    tree = ast.parse(source)
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef)), None)
    if cls is None:
        raise ValueError("no program class in the file")
    have = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    missing = [text for name, text in wanted if name not in have]
    if not missing:
        return source
    lines = source.splitlines(keepends=True)
    end = cls.end_lineno or len(lines)
    insert = "\n" + "\n".join(missing)
    if end > 0 and not lines[end - 1].endswith("\n"):
        insert = "\n" + insert
    return "".join(lines[:end]) + insert + "".join(lines[end:])


def _reference(data: dict) -> str:
    """A comment listing what the program can call."""
    out = ["", "", "# What the program can call (the project's components when this file was made):"]
    for side in ("hub", "app"):
        for c in _comps(data, side):
            spec = specs(side).get(c.get("type"))
            cmds = []
            for k in spec.commands if spec else ():
                if side == "hub" and k.ret_type != NONE:
                    continue
                args = "*values" if k.num_in == VARIADIC else ", ".join(k.in_names[:max(k.num_in, 0)])
                ret = f" -> {TYPE_NAMES[k.ret_type]}" if k.ret_type != NONE else ""
                cmds.append(f"{snake(k.name)}({args}){ret}")
            if cmds:
                out.append(f"#   self.{side}.{comp_name(c)}: " + ", ".join(cmds))
    out.append("#   self.after(ms, fn), self.every(ms, fn), self.log(*values)")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ mode
def description(data: dict) -> dict:
    d = data.get("code")
    return d if isinstance(d, dict) else {}


class CodeMode(Mode):
    name = "code"
    title = "Code"
    description = "Pick components in the columns; write their behaviour as a Python program."
    panes = ("hub", "link", "app")
    functions = False

    def sync(self, data: dict) -> None:
        remove_generated(data)
        uses = description(data).get("uses") or {}
        cmds = [u for u in uses.get("commands") or [] if self._hub(data, u) is not None]
        events = [u for u in uses.get("events") or [] if self._hub(data, u) is not None]
        if not cmds and not events:
            return
        g = {GENERATED_KEY: self.name}
        sockets = data.setdefault("sockets", [])
        hub_fns = data.setdefault("hub", {}).setdefault("functions", [])

        def socket(protocol: str, comment: str) -> list:
            used = {s.get("protocol") for s in sockets if isinstance(s, dict)}
            proto = protocol if protocol not in used else templates.free_protocol(sockets)
            schemas: list = []
            sockets.append({"protocol": proto, **g, "#comment": comment, "commonArgs": [], "schemas": schemas})
            return proto, schemas

        def function(fn: dict):
            fn = {"id": templates.next_function_id(hub_fns), **fn, **g}
            hub_fns.append(fn)
            return fn["id"]

        if cmds:
            _, schemas = socket(TO_HUB, "Code mode: hub commands the program calls (app -> hub)")
            for u in cmds:
                c = self._hub(data, u)
                k = next(k for k in HUB_SPECS[u[0]].commands if k.name == u[2])
                n = max(k.num_in, 0)
                names = [k.in_names[i] if i < len(k.in_names) else f"arg {i}" for i in range(n)]
                args = [{"#name": nm, "type": arg_type(nm, k, i)} for i, nm in enumerate(names)]
                op = {"type": "command", "componentType": u[0], "componentId": c["id"], "commandId": k.id}
                if n:
                    op["inArgs"] = [{"argIndex": i} for i in range(n)]
                fid = function({"#name": f"{comp_name(c)}.{snake(k.name)}", "type": "basic",
                                **({"args": args} if n else {}), "operationBlock": [op]})
                schemas.append({"#name": f"{comp_name(c)}.{snake(k.name)}", **g, MARK: list(u),
                                "constantArgs": [{"type": "char", "value": _CHARS[len(schemas)]}],
                                "args": args,
                                "functions": [{"functionId": fid,
                                               "args": [{"argsIndex": i} for i in range(n)] or None}]})
        if events:
            proto, schemas = socket(TO_APP, "Code mode: hub events the program handles (hub -> app)")
            for u in events:
                c = self._hub(data, u)
                ev = next(e for e in HUB_SPECS[u[0]].events if e.name == u[2])
                sent = event_args(ev)
                fn_args = [{"#name": n, "type": TYPE_NAMES[t]} for n, t in zip(ev.out_names, ev.out_types)]
                si = len(schemas)
                fid = function({"#name": handler_name("hub", c, ev.name), "type": "basic",
                                **({"args": fn_args} if fn_args else {}),
                                "operationBlock": [{"type": "message", "protocol": proto, "schema": si,
                                                    "args": [{"argIndex": i} for i, _ in sent]}]})
                schemas.append({"#name": handler_name("hub", c, ev.name), **g, MARK: list(u),
                                "constantArgs": [{"type": "char", "value": _CHARS[si]}],
                                "args": [{"#name": n, "type": TYPE_NAMES[ev.out_types[i]]} for i, n in sent]})
                events_ = c.setdefault("events", [])
                entry = next((e for e in events_ if isinstance(e, dict) and e.get("eventId") == ev.id), None)
                if entry is None:
                    entry = {"eventId": ev.id, **g}
                    events_.append(entry)
                entry.setdefault("functions", []).append(
                    {"functionId": fid, "args": [{"outArgIndex": i} for i in range(len(fn_args))] or None, **g})

    @staticmethod
    def _hub(data: dict, u) -> dict | None:
        if not (isinstance(u, list) and len(u) == 3 and u[0] in HUB_SPECS):
            return None
        return next((c for c in _comps(data, "hub") if c.get("type") == u[0] and str(c.get("id")) == u[1]), None)

    def issues(self, data: dict) -> list[str]:
        d = description(data)
        if not d.get("file"):
            return ["Code mode: no program yet - use Code > Generate code"]
        return [f"{d['file']} {p}" for p in d.get("problems") or []]


def set_scan(data: dict, uses: Uses) -> None:
    """Store a scan's result (inside Document.apply)."""
    d = data.setdefault("code", {})
    d["uses"] = uses.as_json()
    if uses.problems:
        d["problems"] = uses.problems
    else:
        d.pop("problems", None)
