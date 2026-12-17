"""Code mode: the project is declared by a Python program (see code_api.py).

The program file ("codeFile": "robot.py", beside the project) declares
the hub components, sockets and schemas, the app components, and the app's
behaviour as callbacks. declare() executes it in a declare context (callbacks
are stored, not run) and turns what it created into project JSON:

  - hub.addComponent(c)      -> a hub component (hwSlot passed through);
  - app.addComponent(c)      -> an app component;
  - Socket / Socket.Schema   -> a socket and its schemas, in declaration order
    (LedSocket / MotorSocket / ButtonSocket / TimerSocket are Sockets with fixed schemas);
  - socket.addHandler(schema, fn) for an APP_TO_HUB schema, and a hub
    component's setOn<Event>(fn)  -> fn compiled to a hub function
    (code_hub.py), bound to the schema / event.

set_declared() puts that into the project as generated items (they replace
the previous ones, and any ordinary component the file now declares), so the
columns show what the file declares, read-only. The generated items are the
mode's stored state: sync() has nothing to regenerate. A file that cannot be
executed keeps the previous items and reports its problem (with its line).

stub() writes a new program from the components on screen, in three sections
(Common, App, Hub: foldable # region blocks, titled between DIVIDER lines), or
adds to an existing one the components it does not declare yet; Add puts a
declaration in its section. A hub led / motor / button / timer gets the predefined
socket of its type and its standard hub handlers, written out as Python.

No Qt.
"""

from __future__ import annotations

import ast
import itertools
import re
import sys
import traceback
import types
from dataclasses import dataclass, field
from pathlib import Path

from .. import code_api as A
from ..editor import templates
from ..engine.hardware import SLOT_KEY
from ..engine.specs import APP_SPECS, HUB_SPECS, NONE
from ..engine.variable import TYPE_NAMES
from .base import GENERATED_KEY, Mode, is_generated, remove_generated
from .code_hub import HubCodeError, compile_handler

MARK = "#code"                  # on generated items: {"name": python name, ...}
_module_ids = itertools.count(1)


# ------------------------------------------------------------------ executing the file
def exec_program(path: Path, ctx: A.Context):
    """Execute the program file as a fresh module with ctx current (left current:
    the caller restores the previous context). Returns the module."""
    if "brixbot" not in sys.modules:
        try:
            import brixbot  # noqa: F401  (installed with pip install -e)
        except ImportError:
            sys.modules["brixbot"] = A
    A.set_context(ctx)
    source = Path(path).read_text(encoding="utf-8")
    code = compile(source, str(path), "exec")       # not through import: its .pyc cache can be stale
    module = types.ModuleType(f"brixbot_user_{next(_module_ids)}")
    module.__file__ = str(path)
    exec(code, vars(module))
    return module


def where(exc: BaseException, path: Path) -> str:
    """'line n: ' of the deepest frame in the program file ('' when none)."""
    if isinstance(exc, SyntaxError) and exc.lineno and Path(exc.filename or "").name == Path(path).name:
        return f"line {exc.lineno}: "
    for fr in reversed(traceback.extract_tb(exc.__traceback__)):
        if Path(fr.filename).resolve() == Path(path).resolve():
            return f"line {fr.lineno}: "
    return ""


def describe(exc: BaseException, path: Path) -> str:
    msg = exc.msg if isinstance(exc, SyntaxError) else str(exc)
    kind = "" if isinstance(exc, A.CodeError) else f"{type(exc).__name__}: "
    return f"{where(exc, path)}{kind}{msg}"


# ------------------------------------------------------------------ declare
@dataclass
class Declared:
    hub_components: list[dict] = field(default_factory=list)
    hub_functions: list[dict] = field(default_factory=list)
    sockets: list[dict] = field(default_factory=list)
    app_components: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    failed: bool = False                    # the file did not run: keep the previous items
    keys: set = field(default_factory=set)  # (side, type, id) of every declared component
    names: set = field(default_factory=set)  # every global name in the file
    hub_var: str | None = None
    app_var: str | None = None
    type_sockets: dict = field(default_factory=dict)  # hub component type -> its predefined socket's name


def declare(path: Path, data: dict) -> Declared:
    """Execute the program and serialise what it declares (see the module docstring)."""
    out = Declared()
    ctx = A.Context()
    old = A.set_context(ctx)
    try:
        module = exec_program(Path(path), ctx)
    except (Exception, SystemExit) as exc:      # the user's code (sys.exit() too): report it
        out.problems.append(describe(exc, Path(path)))
        out.failed = True
        return out
    finally:
        A.set_context(old)
    names: dict[int, str] = {}
    for k, v in vars(module).items():
        if not k.startswith("_"):
            out.names.add(k)
            names.setdefault(id(v), k)
    out.hub_var = names.get(id(ctx.hub)) if ctx.hub else None
    out.app_var = names.get(id(ctx.app)) if ctx.app else None
    for sock in ctx.sockets:
        for ctype, cls in A.PREDEFINED_SOCKETS.items():
            if type(sock) is cls and id(sock) in names:
                out.type_sockets.setdefault(ctype, names[id(sock)])
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), str(path))
    _Serialiser(ctx, names, data, out, tree).run()
    return out


class _Serialiser:
    def __init__(self, ctx: A.Context, names: dict[int, str], data: dict, out: Declared, tree: ast.Module):
        self._compiled: dict = {}
        self.ctx, self.names, self.out, self.tree = ctx, names, out, tree
        self.g = {GENERATED_KEY: CodeMode.name}
        self._fn_ids = [f for f in (data.get("hub") or {}).get("functions") or [] if not is_generated(f)]
        self.comp_json: dict[int, dict] = {}

    def name(self, obj, fallback: str) -> str:
        return self.names.get(id(obj), fallback)

    def problem(self, text: str) -> None:
        self.out.problems.append(text)

    def run(self) -> None:
        ctx, out = self.ctx, self.out
        hub_comps = ctx.hub.components if ctx.hub else []
        app_comps = ctx.app.components if ctx.app else []
        for c in ctx.components:
            if not c.added:
                adder = (out.hub_var or "hub") if c.SIDE == "hub" else (out.app_var or "app")
                self.problem(f"{self.name(c, repr(c))} is never added ({adder}.addComponent)")
        for side, comps, specs, target in (("hub", hub_comps, HUB_SPECS, out.hub_components),
                                           ("app", app_comps, APP_SPECS, out.app_components)):
            for c in comps:
                var = self.name(c, f"{c.type}{c.id}")
                j = {"type": c.type, "id": c.id, "#name": var, **self.g, MARK: {"name": var}}
                if side == "hub" and c.hwSlot is not None:
                    j[SLOT_KEY] = c.hwSlot
                if c.args:
                    j["args"] = [{"key": k, "value": v} for k, v in c.args.items() if k != "hwSlot"]
                if side == "app":
                    cbs = [f"{ev} → {getattr(fn, '__name__', 'callback')}" for ev, fns in c.callbacks.items()
                           for fn in fns]
                    if cbs:
                        j[MARK]["uses"] = cbs
                target.append(j)
                self.comp_json[id(c)] = j
                out.keys.add((side, c.type, c.id))
        for s in ctx.sockets:
            out.sockets.append(self.socket(s))
        for c in ctx.components:
            if c.SIDE == "hub" and c.handlers and not c.added:
                self.problem(f"{self.name(c, repr(c))}: its handlers need it added to the hub")
        for c in hub_comps:
            for event, fns in c.handlers.items():
                for fn in fns:
                    self.event_handler(c, event, fn)

    # ---------------------------------------------------------------- items
    def function(self, fn: dict) -> str:
        fid = templates.next_function_id(self._fn_ids)
        fn = {"id": fid, **fn, **self.g}
        self._fn_ids.append(fn)
        self.out.hub_functions.append(fn)
        return fid

    def uses(self, comp, text: str) -> None:
        j = self.comp_json.get(id(comp))
        if j is not None:
            j[MARK].setdefault("uses", []).append(text)

    def socket(self, s: A.Socket) -> dict:
        var = self.name(s, s.protocol)
        schemas = []
        for si, sc in enumerate(s.schemas):
            svar = self.name(sc, sc.name)
            j = {"#name": sc.name, MARK: {"name": svar, "direction": sc.direction},
                 "constantArgs": [f.json(constant=True) for f in sc.constantArgs],
                 "args": [f.json() for f in sc.args]}
            if sc.ack:
                j["ack"] = True
            bindings = []
            if sc.direction == A.Schema.Direction.APP_TO_HUB:
                for fn in sc.handlers:
                    fid = self.schema_handler(s, sc, fn)
                    if fid is not None:
                        refs = [{"commonArgsIndex": i} for i in range(len(sc.commonArgs))] + \
                               [{"argsIndex": i} for i in range(len(sc.args))]
                        bindings.append({"functionId": fid, **({"args": refs} if refs else {})})
            if bindings:
                j["functions"] = bindings
            schemas.append(j)
        return {"protocol": s.protocol, "#name": var, **self.g, MARK: {"name": var},
                "commonArgs": [f.json() for f in s.commonArgs], "schemas": schemas}

    def compile(self, fn, params: list[tuple[str, str]], label: str):
        """fn compiled to a hub function (added), or None with the problem reported.
        A function registered more than once with the same parameters (a handler
        shared by several components) is compiled once: one hub function, bound
        to each of them."""
        key = (id(fn), tuple(params))
        if key not in self._compiled:
            self._compiled[key] = self._compile(fn, params, label)
        return self._compiled[key]

    def _compile(self, fn, params: list[tuple[str, str]], label: str):
        try:
            done = compile_handler(self.tree, fn, params)
        except HubCodeError as exc:
            self.problem(f"{f'line {exc.line}: ' if exc.line else ''}{label}: {exc}")
            return None
        for comp, cmd, cond in done.commands:
            if not comp.added:
                self.problem(f"{label}: {self.name(comp, repr(comp))} is not added to the hub")
                return None
        fid = self.function(done.function)
        for comp, cmd, cond in done.commands:
            self.uses(comp, f"{cmd} ← {label}{f' if {cond}' if cond and cond != 'else' else ''}")
        return fid

    def schema_handler(self, s: A.Socket, sc: A.Schema, fn) -> str | None:
        return self.compile(fn, [(f.name, f.type) for f in sc.fields], f"{s.protocol} {sc.name}")

    def event_handler(self, comp: A.HubComponent, event: str, fn) -> None:
        ev = comp.event_spec(event)
        label = f"{self.name(comp, repr(comp))} {event}"
        fid = self.compile(fn, [(n, TYPE_NAMES[t]) for n, t in zip(ev.out_names, ev.out_types)], label)
        if fid is None:
            return
        self._bind_event(comp, ev, fid)
        self.uses(comp, f"{event} → {getattr(fn, '__name__', 'handler')}")

    @staticmethod
    def _event_args(ev) -> dict:
        if not ev.out_types:
            return {}
        return {"args": [{"#name": n, "type": TYPE_NAMES[t]} for n, t in zip(ev.out_names, ev.out_types)]}

    def _bind_event(self, comp: A.HubComponent, ev, fid: str) -> None:
        j = self.comp_json[id(comp)]
        events = j.setdefault("events", [])
        entry = next((e for e in events if e["eventId"] == ev.id), None)
        if entry is None:
            entry = {"eventId": ev.id, "functions": []}
            events.append(entry)
        b = {"functionId": fid}
        if ev.out_types:
            b["args"] = [{"outArgIndex": i} for i in range(len(ev.out_types))]
        entry["functions"].append(b)


def set_declared(data: dict, d: Declared) -> None:
    """Put a declare() result into the project (inside Document.apply)."""
    desc = data.get("code") if isinstance(data.get("code"), dict) else {}
    if d.problems:
        desc["problems"] = list(d.problems)
    else:
        desc.pop("problems", None)
    desc.pop("uses", None)                          # the first Code mode's scan result
    if desc:
        data["code"] = desc
    else:
        data.pop("code", None)
    if d.failed:
        return
    remove_generated(data)
    for side, comps in (("hub", d.hub_components), ("app", d.app_components)):
        part = data.setdefault(side, {})
        mine = [c for c in part.get("components") or []
                if not (isinstance(c, dict) and (side, c.get("type"), str(c.get("id"))) in d.keys)]
        part["components"] = mine + [dict(c) for c in comps]
    hub = data.setdefault("hub", {})
    hub["functions"] = list(hub.get("functions") or []) + d.hub_functions
    data["sockets"] = list(data.get("sockets") or []) + d.sockets


# ------------------------------------------------------------------ stub
HEADER = '''"""BrixBot program (Code mode).

One program, run by two machines:
  Common  the sockets and the hub components both sides use;
  App     app components and callbacks, run by the app in Python (callbacks
          must return quickly; use after(ms, fn) / every(ms, fn) for later
          work and log(...) to print);
  Hub     hub-only components and hub handlers, compiled to hub functions:
          straight statements or one if / elif / else, comparisons of the
          handler's parameters, hub component commands, comp.send<Event>(...)
          and socket.write(...).
A hub component's command, e.g. ledA.on(), sends a message when an app
callback calls it, and drives the hardware when a hub handler does.
"""

from brixbot import *

'''

SOCKET_EXAMPLE = """# Your own socket: Socket("XXXX0", schemas=[Socket.Schema(...), ...]). A hub component
# given socket=... sends the schema named after each command (ledA.on() -> "on");
# setSchema(command, schema) maps any other. Add > Socket writes a skeleton."""

HUB_PLACEHOLDER = "# hub handlers: def ...(...), then socket.addHandler(...) / component.setOn...(...)"

# The program's sections, in file order. Each is a "# region <title>" ...
# "# endregion" block, which editors fold, with its title between two DIVIDER
# lines. Common comes first: the other two use its sockets and components.
DIVIDER = "#" + "-" * 68
SECTIONS = {"common": "Common", "app": "App", "hub": "Hub"}
ENDREGION = "# endregion"
_DIVIDER_RE = r"#-{20,}[ \t]*"
_SOCKET_NAMES = {"led": "ledsSocket", "motor": "motorsSocket", "button": "buttonsSocket",
                 "timer": "timersSocket"}


def _banner(section: str) -> str:
    return f"{DIVIDER}\n# region {SECTIONS[section]}\n{DIVIDER}\n"


def _section(section: str, text: str) -> str:
    return f"{_banner(section)}\n{text}\n\n{ENDREGION}"


def _insert(source: str, section: str, text: str) -> str:
    """source with text added at the end of its section: before its "# endregion"
    (or the next divider, if that comes first). A file without the section gets it
    appended at its end."""
    m = re.search(rf"^{_DIVIDER_RE}\n#[ \t]*(region[ \t]+)?{SECTIONS[section]}\b[^\n]*\n{_DIVIDER_RE}\n",
                  source, re.M)
    if m is None:
        return source.rstrip("\n") + "\n\n\n" + _section(section, text) + "\n"
    nxt = re.compile(rf"^(#[ \t]*endregion\b|{_DIVIDER_RE}$)", re.M).search(source, m.end())
    end = nxt.start() if nxt else len(source)
    body = source[m.end():end].rstrip("\n")
    head = source[:m.end()] + body + ("\n\n\n" if body.strip() else "\n")
    tail = source[end:]
    if not tail:
        return head + text + "\n"
    gap = "\n\n" if tail.lstrip("#").lstrip().startswith("endregion") else "\n\n\n"
    return head + text + gap + tail


def _ordinary(data: dict, side: str, generated: bool = False) -> list[dict]:
    return [c for c in (data.get(side) or {}).get("components") or []
            if isinstance(c, dict) and (generated or not is_generated(c))]


def _cap(name: str) -> str:
    return name[0].upper() + name[1:]


def predefined_schemas(ctype: str) -> list[A.Schema]:
    """The schemas of a hub component type's predefined socket ([] when it has none)."""
    cls = A.PREDEFINED_SOCKETS.get(ctype)
    if cls is None:
        return []
    old = A.set_context(A.Context())
    try:
        return cls().schemas
    finally:
        A.set_context(old)


def socket_comment(ctype: str) -> str:
    """The comment Generate code writes above a predefined socket: one line per schema
    (name, direction, payload, what it means)."""
    cls = A.PREDEFINED_SOCKETS[ctype]
    arrow = {A.Schema.Direction.APP_TO_HUB: "app -> hub", A.Schema.Direction.HUB_TO_APP: "hub -> app"}
    rows = []
    for sc in predefined_schemas(ctype):
        payload = " ".join([f.name for f in sc.commonArgs] + [repr(f.value) for f in sc.constantArgs]
                           + [f.name for f in sc.args])
        rows.append((sc.name, arrow[sc.direction], payload, sc.description))
    w = [max(len(r[i]) for r in rows) for i in range(3)]
    lines = [f"# {cls.__name__}: one message per schema (payload: the fields in order)"]
    lines += [f"#   {n:<{w[0]}}  {d:<{w[1]}}  {pl:<{w[2]}}  {desc}" for n, d, pl, desc in rows]
    return "\n".join(lines)


def _standard_handlers(ctype: str, name: str, cid: str, sock: str) -> list[str]:
    """The hub handlers a component with its predefined socket needs: an APP_TO_HUB
    schema runs the command of its name; a hub event sends the HUB_TO_APP schema of
    its name."""
    out = []
    spec = HUB_SPECS[ctype]
    for sc in predefined_schemas(ctype):
        params = [f.name for f in sc.fields]
        if sc.direction == A.Schema.Direction.APP_TO_HUB:
            fn = f"{name}_on{_cap(sc.name)}"
            out.append(f"def {fn}({', '.join(params)}):\n    if {params[0]} == {cid!r}:\n"
                       f"        {name}.{sc.name}({', '.join(params[1:])})\n\n\n"
                       f"{sock}.addHandler({sc.name!r}, {fn})")
        else:
            ev = next((e for e in spec.events if e.name == sc.name), None)
            if ev is None:
                continue
            fn = f"{name}_on{_cap(ev.name)}"
            values = ", ".join(n for n in params if n != "id")
            out.append(f"def {fn}({', '.join(ev.out_names)}):\n"
                       f"    {name}.send{_cap(ev.name)}({values})\n\n\n"
                       f"{name}.setOn{_cap(ev.name)}({fn})")
    return out


def _shared_handlers(ctype: str, sock: str, members: list[tuple[str, str]], fn_name,
                     write_events: bool = False) -> list[str]:
    """The standard hub handlers of several components sharing a predefined socket,
    one per schema: an if / elif chain on id, so each schema costs one hub function
    however many components there are. members: (variable, id). fn_name(base)
    returns a free name. An event that carries no id (led flashComplete) cannot
    tell the components apart: it keeps one handler per component.
    write_events: an event handler is one socket.write(schema, False, id, ...)
    instead of the if / elif chain of comp.send<Event>(...) - shorter in the
    hub config, as it needs no conditions."""
    out = []
    spec = HUB_SPECS[ctype]
    base = sock[:-len("Socket")] if sock.endswith("Socket") and sock != "Socket" else sock
    for sc in predefined_schemas(ctype):
        params = [f.name for f in sc.fields]
        if sc.direction == A.Schema.Direction.APP_TO_HUB:
            fn = fn_name(f"{base}_on{_cap(sc.name)}")
            branches = "".join(f"    {'if' if i == 0 else 'elif'} {params[0]} == {cid!r}:\n"
                               f"        {name}.{sc.name}({', '.join(params[1:])})\n"
                               for i, (name, cid) in enumerate(members))
            out.append(f"def {fn}({', '.join(params)}):\n{branches}\n\n{sock}.addHandler({sc.name!r}, {fn})")
            continue
        ev = next((e for e in spec.events if e.name == sc.name), None)
        if ev is None:
            continue
        values = ", ".join(n for n in params if n != "id")
        if not ev.out_names or ev.out_names[0] != "id":
            for name, _cid in members:
                fn = f"{name}_on{_cap(ev.name)}"
                out.append(f"def {fn}({', '.join(ev.out_names)}):\n"
                           f"    {name}.send{_cap(ev.name)}({values})\n\n\n"
                           f"{name}.setOn{_cap(ev.name)}({fn})")
            continue
        fn = fn_name(f"{base}_on{_cap(ev.name)}")
        if write_events:
            branches = f"    {sock}.write({sc.name!r}, False, {', '.join(params)})\n"
        else:
            branches = "".join(f"    {'if' if i == 0 else 'elif'} id == {cid!r}:\n"
                               f"        {name}.send{_cap(ev.name)}({values})\n"
                               for i, (name, cid) in enumerate(members))
        binds = "\n".join(f"{name}.setOn{_cap(ev.name)}({fn})" for name, _cid in members)
        out.append(f"def {fn}({', '.join(ev.out_names)}):\n{branches}\n\n{binds}")
    return out


def _app_handlers(ctype: str, sock: str) -> list[str]:
    """App callbacks for a new predefined socket's HUB_TO_APP schemas."""
    out = []
    for sc in predefined_schemas(ctype):
        if sc.direction == A.Schema.Direction.HUB_TO_APP:
            fn = f"{sock}_on{_cap(sc.name)}"
            out.append(f"def {fn}({', '.join(f.name for f in sc.fields)}):\n    pass\n\n\n"
                       f"{sock}.addHandler({sc.name!r}, {fn})")
    return out


def stub(data: dict, source: str | None = None, declared: Declared | None = None,
         generated: bool = False, shared: bool = True, write_events: bool = False) -> str:
    """A new program declaring the components on screen, in the Common / App / Hub
    sections, or (source given, with declared = declare() of it) source plus the
    components it does not declare yet, each put in its section. Nothing already
    written is changed. generated: also the components an earlier program declared
    (a new program replacing one that no longer runs).

    A hub led / motor / button / timer goes in Common with the predefined socket of its
    type (made when the file has none), and its standard handlers go in Hub: with
    shared, the new components of one socket share one handler per schema
    (_shared_handlers; write_events: an event's is one socket.write), else each
    gets its own."""
    have = declared.keys if declared else set()
    taken = set(declared.names) if declared else set()
    hub_var = (declared.hub_var if declared else None)
    app_var = (declared.app_var if declared else None)
    type_sockets = dict(declared.type_sockets) if declared else {}
    protocols = [s for s in data.get("sockets") or [] if isinstance(s, dict)
                 and (source is not None or not is_generated(s))]
    blocks: dict[str, list[str]] = {"common": [], "app": [], "hub": []}
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}   # (type, socket) -> (variable, id)

    def var(base: str) -> str:
        name, n = base, 2
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        taken.add(name)
        return name

    def comp_var(side: str, c: dict) -> str:
        base = f"{c['type']}{c['id']}"
        return var(f"{side}{_cap(c['type'])}{c['id']}" if base in taken else base)

    def socket_for(ctype: str) -> str:
        if ctype in type_sockets:
            return type_sockets[ctype]
        cls = A.PREDEFINED_SOCKETS[ctype]
        default = cls.__init__.__defaults__[0]
        used = {s.get("protocol") for s in protocols}
        proto = default if default not in used else templates.free_protocol(protocols)
        protocols.append({"protocol": proto})
        name = type_sockets[ctype] = var(_SOCKET_NAMES[ctype])
        blocks["common"].append(f"{socket_comment(ctype)}\n{name} = {cls.__name__}({proto!r})")
        blocks["app"].extend(_app_handlers(ctype, name))
        return name

    for side, specs in (("hub", HUB_SPECS), ("app", APP_SPECS)):
        for c in _ordinary(data, side, generated):
            key = (side, c.get("type"), str(c.get("id")))
            if key in have or c.get("type") not in specs:
                continue
            name = comp_var(side, c)
            args = [repr(str(c["id"]))]
            if side == "hub" and isinstance(c.get(SLOT_KEY), int):
                args.append(f"hwSlot={c[SLOT_KEY]}")
            for a in c.get("args") or []:
                if isinstance(a, dict) and a.get("key") in specs[c["type"]].init_args and a.get("value") is not None:
                    args.append(f"{a['key']}={a['value']!r}")
            sock = socket_for(c["type"]) if side == "hub" and c["type"] in A.PREDEFINED_SOCKETS else None
            if sock:
                args.append(f"socket={sock}")
                if c["type"] == "button" and not any(isinstance(a, dict) and a.get("key") == "releaseActive"
                                                     for a in c.get("args") or []):
                    args.append("releaseActive=True")   # the hub sends release events only then
            decl = f"{name} = {A.class_for(side, c['type'])}({', '.join(args)})\n{{{side}}}.addComponent({name})"
            if side == "app":                       # the component, then its callbacks
                parts = [decl]
                for ev in specs[c["type"]].events:
                    cb = f"{name}_on{_cap(ev.name)}"
                    parts.append(f"def {cb}({', '.join(ev.out_names)}):\n    pass\n\n\n"
                                 f"{name}.setOn{_cap(ev.name)}({cb})")
                blocks["app"].append("\n\n\n".join(parts))
            elif sock:                              # Common; its standard handlers in Hub
                blocks["common"].append(decl)
                groups.setdefault((c["type"], sock), []).append((name, str(c["id"])))
            else:
                blocks["hub"].append(decl)

    for (ctype, sock), members in groups.items():
        if shared and len(members) > 1:
            blocks["hub"].extend(_shared_handlers(ctype, sock, members, var, write_events))
        else:
            for name, cid in members:
                blocks["hub"].extend(_standard_handlers(ctype, name, cid, sock))

    def fill(text: str) -> str:
        return text.replace("{hub}", hub_var or "hub").replace("{app}", app_var or "app")

    def text_of(section: str, head: list[str]) -> str:
        return fill("\n\n\n".join(head + blocks[section]))

    if source is None:
        common = text_of("common", ["hub = Hub()\napp = App()", SOCKET_EXAMPLE])
        app = text_of("app", []) + ("\n\n\n" if blocks["app"] else "") + \
            'def onStart():\n    log("running")\n\n\napp.setOnStart(onStart)'
        hub = text_of("hub", []) or HUB_PLACEHOLDER
        out = [HEADER.rstrip("\n"), _section("common", common), _section("app", app), _section("hub", hub)]
        return "\n\n\n".join(out) + "\n"
    head = []
    if (blocks["common"] or blocks["hub"]) and not hub_var:
        head.append("hub = Hub()")
    if blocks["app"] and not app_var:
        head.append("app = App()")
    if head:
        blocks["common"].insert(0, "\n".join(head))
    for section in ("common", "app", "hub"):
        if blocks[section]:
            source = _insert(source, section, text_of(section, []))
    return source


def add_declaration(source: str, declared: Declared, side: str, ctype: str, data: dict, slot=None) -> str:
    """source plus a new component's declaration (Add in Code mode): a free id,
    and the given hardware slot (a hub component)."""
    comps = (data.get(side) or {}).get("components") or []
    c = templates.new_component(side, ctype, comps, slot)
    return stub({side: {"components": [c]}, "sockets": data.get("sockets") or []}, source, declared)


def add_socket_declaration(source: str, declared: Declared, data: dict) -> str:
    """source plus a socket skeleton (Add > Socket in Code mode): in Common a free
    protocol and its schema list (one APP_TO_HUB schema, payload <id>1), in Hub a
    commented handler, with what to fill in as comments. It declares as it is."""
    proto = templates.free_protocol([s for s in data.get("sockets") or [] if isinstance(s, dict)])
    first = proto[:4].lower() + proto[4:]           # SOCKA -> sockA
    base, n = first, 2
    while f"{base}Socket" in declared.names or f"{base}Schemas" in declared.names:
        base, n = f"{first}_{n}", n + 1
    sock, schemas = f"{base}Socket", f"{base}Schemas"
    hub_comp, command, hub_id = "<hub component>", "<command>", "<id>"
    for c in (data.get("hub") or {}).get("components") or []:
        mark = c.get(MARK) if isinstance(c, dict) else None
        spec = HUB_SPECS.get(c.get("type")) if isinstance(c, dict) else None
        cmd = next((k for k in spec.commands if k.ret_type == NONE and k.num_in == 0), None) if spec else None
        if isinstance(mark, dict) and cmd is not None:
            hub_comp, command, hub_id = mark["name"], cmd.name, c.get("id")
            break
    common = (
        f'{schemas} = [\n'
        f'    Socket.Schema("message", Socket.Schema.Direction.APP_TO_HUB,   # or HUB_TO_APP\n'
        f'        [VariableType("id", VariableType.Type.CHAR)],             # common args (shared by the socket\'s schemas)\n'
        f'        [VariableType("cmd", VariableType.Type.CHAR, "1")],       # constant args\n'
        f'        []),                                                      # args, e.g. VariableType("percent", VariableType.Type.UINT8)\n'
        f']\n'
        f'{sock} = Socket("{proto}", schemas={schemas})\n'
        f'# {hub_comp}.setSchema("{command}", {sock}.schema("message"))   # then {hub_comp}.{command}() in a callback sends it')
    hub = (
        f'# def {sock}_onMessage(id):                     # runs on the hub when "message" arrives\n'
        f'#     if id == {hub_id!r}:\n'
        f'#         {hub_comp}.{command}()\n'
        f'# {sock}.addHandler("message", {sock}_onMessage)\n'
        f'# (HUB_TO_APP: send it from a hub handler, {sock}.write("message", False, id),\n'
        f'#  and handle it in the app with {sock}.addHandler("message", <function>))')
    return _insert(_insert(source, "common", common), "hub", hub)


# ------------------------------------------------------------------ mode
FILE_KEY = "codeFile"            # the program file, relative to the project file


def code_file(data: dict) -> str | None:
    f = data.get(FILE_KEY)
    return f if isinstance(f, str) and f else None


def set_code_file(data: dict, name: str) -> None:
    data[FILE_KEY] = name


def description(data: dict) -> dict:
    """Code mode's own state ("code": {"problems": [...]}, kept only while there are some)."""
    d = data.get("code")
    return d if isinstance(d, dict) else {}


class CodeMode(Mode):
    name = "code"
    title = "Code"
    description = "Declare the project and its behaviour in a Python program."
    panes = ("hub", "link", "app")
    functions = False
    from_components = True

    def issues(self, data: dict) -> list[str]:
        name = code_file(data)
        if name is None:
            return ["Code mode: no program yet - use Code > Generate code"]
        return [f"{name} {p}" for p in description(data).get("problems") or []]
