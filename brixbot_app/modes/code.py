"""Code mode: the project is declared by a Python program (see code_api.py).

The program file ("code": {"file": "robot.py"}, beside the project) declares
the hub components, sockets and schemas, the app components, and the app's
behaviour as callbacks. declare() executes it in a declare context (callbacks
are stored, not run) and turns what it created into project JSON:

  - hub.addComponent(c)      -> a hub component (hwSlot passed through);
  - app.addComponent(c)      -> an app component;
  - Socket / Socket.Schema   -> a socket and its schemas, in declaration order;
  - schema.addHubAction(cmd, *args, when=)  -> a hub function bound to the schema
    (basic, or conditional on when=), its args the schema's value fields;
  - schema.sendOnHubEvent(c, event)         -> a hub function bound to c's event
    that sends the schema (fields take the event's values by name);
  - c.onHubEvent(event, cmd, *args)         -> a hub function bound to c's event.

set_declared() puts that into the project as generated items (they replace
the previous ones, and any ordinary component the file now declares), so the
columns show what the file declares, read-only. The generated items are the
mode's stored state: sync() has nothing to regenerate. A file that cannot be
executed keeps the previous items and reports its problem (with its line).

stub() writes a new program from the components on screen, in three sections
(App, Hub, Sockets: foldable # region blocks, titled between DIVIDER lines), or adds to an existing one
the components it does not declare yet; Add puts a declaration in its section.

No Qt.
"""

from __future__ import annotations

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


def declare(path: Path, data: dict) -> Declared:
    """Execute the program and serialise what it declares (see the module docstring)."""
    out = Declared()
    ctx = A.Context()
    old = A.set_context(ctx)
    try:
        module = exec_program(Path(path), ctx)
    except Exception as exc:                    # the user's code: report it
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
    _Serialiser(ctx, names, data, out).run()
    return out


class _Serialiser:
    def __init__(self, ctx: A.Context, names: dict[int, str], data: dict, out: Declared):
        self.ctx, self.names, self.out = ctx, names, out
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
        for c in hub_comps:
            for event, cmd, args in c.hubEvents:
                self.hub_event(c, event, cmd, args)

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

    def target_ok(self, cmd: A.HubCommand, what: str) -> bool:
        if not cmd.component.added:
            self.problem(f"{what}: {self.name(cmd.component, repr(cmd.component))} is not added to the hub")
            return False
        return True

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
            for cmd, args, when in sc.hubActions:
                fid = self.hub_action(s, sc, cmd, args, when)
                if fid is not None:
                    nc = len(sc.commonArgs)
                    refs = [{"commonArgsIndex": i} for i in range(nc)] + \
                           [{"argsIndex": i} for i in range(len(sc.args))]
                    bindings.append({"functionId": fid, **({"args": refs} if refs else {})})
            if bindings:
                j["functions"] = bindings
            for comp, event in sc.hubSources:
                self.hub_source(s, si, sc, comp, event)
            schemas.append(j)
        return {"protocol": s.protocol, "#name": var, **self.g, MARK: {"name": var},
                "commonArgs": [f.json() for f in s.commonArgs], "schemas": schemas}

    def hub_action(self, s: A.Socket, sc: A.Schema, cmd: A.HubCommand, args: tuple, when: dict) -> str | None:
        label = f"{s.protocol} {sc.name}"
        if not self.target_ok(cmd, label):
            return None
        fields = sc.fields
        op = self._command_op(cmd, args, lambda a: sc.field(a) if isinstance(a, str) else None)
        fn = {"#name": f"{label} → {cmd!r}".replace("<", "").replace(">", ""), "type": "basic",
              **({"args": [{"#name": f.name, "type": f.type} for f in fields]} if fields else {})}
        cond = ""
        if when:
            fn["type"] = "conditional"
            fn["conditionBlock"] = {"conditionGroups": [{
                "type": "if",
                "conditions": [{"leftVar": {"argIndex": sc.field(k)}, "operator": "equal", "rightFixedVal": v}
                               for k, v in when.items()],
                **({"connectors": ["and"] * (len(when) - 1)} if len(when) > 1 else {}),
                "onTrue": [op]}]}
            cond = " if " + " and ".join(f"{k} = {v}" for k, v in when.items())
        else:
            fn["operationBlock"] = [op]
        self.uses(cmd.component, f"{cmd.name} ← {label}{cond}")
        return self.function(fn)

    def hub_source(self, s: A.Socket, si: int, sc: A.Schema, comp: A.HubComponent, event: str) -> None:
        label = f"{s.protocol} {sc.name}"
        if not comp.added:
            self.problem(f"{label}: {self.name(comp, repr(comp))} is not added to the hub")
            return
        ev = comp.event_spec(event)
        refs = []
        for f in sc.fields:
            if f.name in ev.out_names:
                refs.append({"argIndex": ev.out_names.index(f.name)})
            elif f.name == "id":
                refs.append({"fixedVal": comp.id})
            else:
                self.problem(f"{label}: field {f.name!r} is not a value of {comp!r} {event} "
                             f"(it has: {', '.join(ev.out_names) or 'none'})")
                return
        fid = self.function({
            "#name": f"{comp!r} {event} → {label}".replace("<", "").replace(">", ""), "type": "basic",
            **self._event_args(ev),
            "operationBlock": [{"type": "message", "protocol": s.protocol, "schema": si, "args": refs}]})
        self._bind_event(comp, ev, fid)
        self.uses(comp, f"{event} → {label}")

    def hub_event(self, comp: A.HubComponent, event: str, cmd: A.HubCommand, args: tuple) -> None:
        if not comp.added:
            return                                  # reported as never added
        label = f"{self.name(comp, repr(comp))} {event}"
        if not self.target_ok(cmd, label):
            return
        ev = comp.event_spec(event)
        op = self._command_op(cmd, args, lambda a: ev.out_names.index(a)
                              if isinstance(a, str) and a in ev.out_names else None)
        fid = self.function({"#name": f"{comp!r} {event} → {cmd!r}".replace("<", "").replace(">", ""),
                             "type": "basic", **self._event_args(ev), "operationBlock": [op]})
        self._bind_event(comp, ev, fid)
        self.uses(comp, f"{event} → {cmd!r}".replace("<", "").replace(">", ""))
        if cmd.component is not comp:
            self.uses(cmd.component, f"{cmd.name} ← {label}")

    @staticmethod
    def _command_op(cmd: A.HubCommand, args: tuple, arg_index) -> dict:
        op = {"type": "command", "componentType": cmd.component.type, "componentId": cmd.component.id,
              "commandId": cmd.spec.id}
        if args:
            refs = []
            for a in args:
                i = arg_index(a)
                refs.append({"argIndex": i} if i is not None else {"fixedVal": a})
            op["inArgs"] = refs
        return op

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
    desc = data.setdefault("code", {})
    if d.problems:
        desc["problems"] = list(d.problems)
    else:
        desc.pop("problems", None)
    desc.pop("uses", None)                          # the first Code mode's scan result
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

The app runs this file to learn the project: the hub components, the sockets
and the app components it declares. Callbacks run in the app and must return
quickly; use after(ms, fn) / every(ms, fn) for later work and log(...) to print.
"""

from brixbot import *

'''

SOCKET_EXAMPLE = """# Sockets carry messages between app and hub. For example, to turn a hub led on:
#   ledSocket = Socket("LEDS0")
#   ledOn = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,
#                         [VariableType("id", VariableType.Type.CHAR)],
#                         [VariableType("cmd", VariableType.Type.CHAR, "1")])
#   ledOn.addHubAction(ledA.on, when={"id": "A"})    # what the hub does when it arrives
#   ledSocket.addSchema(ledOn)
#   ledA.setSchema("on", ledOn)                      # then ledA.on() in a callback sends it"""

# The program's sections, in file order. Sockets come last: they use the hub
# components and the app callbacks. (Callbacks may name hub components and
# schemas declared further down: they only run later.) Each section is a
# "# region <title>" ... "# endregion" block, which editors fold, with its
# title between two DIVIDER lines.
DIVIDER = "#" + "-" * 68
SECTIONS = {"app": "App", "hub": "Hub", "sockets": "Sockets"}
ENDREGION = "# endregion"
_DIVIDER_RE = r"#-{20,}[ \t]*"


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


def stub(data: dict, source: str | None = None, declared: Declared | None = None,
         generated: bool = False) -> str:
    """A new program declaring the components on screen, in the App / Hub / Sockets
    sections, or (source given, with declared = declare() of it) source plus the
    components it does not declare yet, each put in its section. Nothing already
    written is changed. generated: also the components an earlier program declared
    (a new program replacing one that no longer runs)."""
    have = declared.keys if declared else set()
    taken = set(declared.names) if declared else set()
    hub_var = (declared.hub_var if declared else None)
    app_var = (declared.app_var if declared else None)
    blocks: dict[str, list[str]] = {"hub": [], "app": []}

    def var(side: str, c: dict) -> str:
        base = f"{c['type']}{c['id']}"
        if base in taken:
            base = f"{side}{c['type'][0].upper()}{c['type'][1:]}{c['id']}"
        name, n = base, 2
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        taken.add(name)
        return name

    for side, specs in (("hub", HUB_SPECS), ("app", APP_SPECS)):
        for c in _ordinary(data, side, generated):
            key = (side, c.get("type"), str(c.get("id")))
            if key in have or c.get("type") not in specs:
                continue
            name = var(side, c)
            args = [repr(str(c["id"]))]
            if side == "hub" and isinstance(c.get(SLOT_KEY), int):
                args.append(f"hwSlot={c[SLOT_KEY]}")
            for a in c.get("args") or []:
                if isinstance(a, dict) and a.get("key") in specs[c["type"]].init_args and a.get("value") is not None:
                    args.append(f"{a['key']}={a['value']!r}")
            parts = [f"{name} = {A.class_for(side, c['type'])}({', '.join(args)})\n{{{side}}}.addComponent({name})"]
            if side == "app":                       # the component, then its callbacks
                for ev in specs[c["type"]].events:
                    cb = f"{name}_on{ev.name[0].upper()}{ev.name[1:]}"
                    params = ", ".join(ev.out_names)
                    parts.append(f"def {cb}({params}):\n    pass\n\n\n"
                                 f"{name}.setOn{ev.name[0].upper()}{ev.name[1:]}({cb})")
            blocks[side].append("\n\n\n".join(parts))

    def fill(text: str) -> str:
        return text.replace("{hub}", hub_var or "hub").replace("{app}", app_var or "app")

    def text_of(side: str, var_line: str | None) -> str:
        return fill("\n\n\n".join(([var_line] if var_line else []) + blocks[side]))

    if source is None:
        app = text_of("app", "app = App()") + ('\n\n\ndef onStart():\n    log("running")\n\n\n'
                                              "app.setOnStart(onStart)")
        out = [HEADER.rstrip("\n"), _section("app", app), _section("hub", text_of("hub", "hub = Hub()")),
               _section("sockets", SOCKET_EXAMPLE)]
        return "\n\n\n".join(out) + "\n"
    for side, have_var, line in (("app", app_var, "app = App()"), ("hub", hub_var, "hub = Hub()")):
        if blocks[side]:
            source = _insert(source, side, text_of(side, None if have_var else line))
    return source


def add_declaration(source: str, declared: Declared, side: str, ctype: str, data: dict, slot=None) -> str:
    """source plus a new component's declaration (Add in Code mode): a free id,
    and the given hardware slot (a hub component)."""
    comps = (data.get(side) or {}).get("components") or []
    c = templates.new_component(side, ctype, comps, slot)
    return stub({side: {"components": [c]}}, source, declared)


def add_socket_declaration(source: str, declared: Declared, data: dict) -> str:
    """source plus a socket skeleton (Add > Socket in Code mode): a free protocol and one
    APP_TO_HUB schema, payload <id>1, with what to fill in as comments. It declares as it is."""
    proto = templates.free_protocol([s for s in data.get("sockets") or [] if isinstance(s, dict)])
    first = proto[:4].lower() + proto[4:]           # SOCKA -> sockA
    base, n = first, 2
    while f"{base}Socket" in declared.names or f"{base}Schema" in declared.names:
        base, n = f"{first}_{n}", n + 1
    sock, schema = f"{base}Socket", f"{base}Schema"
    hub_comp, command = "<hub component>", "<command>"
    for c in (data.get("hub") or {}).get("components") or []:
        mark = c.get(MARK) if isinstance(c, dict) else None
        spec = HUB_SPECS.get(c.get("type")) if isinstance(c, dict) else None
        cmd = next((k for k in spec.commands if k.ret_type == NONE and k.num_in == 0), None) if spec else None
        if isinstance(mark, dict) and cmd is not None:
            hub_comp, command = mark["name"], cmd.name
            hub_id = c.get("id")
            break
    else:
        hub_id = "<id>"
    text = f'''{sock} = Socket("{proto}")
{schema} = Socket.Schema("message", Socket.Schema.Direction.APP_TO_HUB,   # or HUB_TO_APP
        [VariableType("id", VariableType.Type.CHAR)],             # common args (the same for all the socket's schemas)
        [VariableType("cmd", VariableType.Type.CHAR, "1")],       # constant args
        [])                                                       # args, e.g. VariableType("percent", VariableType.Type.UINT8)
# {schema}.addHubAction({hub_comp}.{command}, when={{"id": {hub_id!r}}})   # what the hub does when it arrives
# {hub_comp}.setSchema("{command}", {schema})                        # then {hub_comp}.{command}() in a callback sends it
# (HUB_TO_APP: {schema}.sendOnHubEvent(<hub component>, "<event>") and {schema}.addHandler(<function>))
{sock}.addSchema({schema})'''
    return _insert(source, "sockets", text)


# ------------------------------------------------------------------ mode
def description(data: dict) -> dict:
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
        d = description(data)
        if not d.get("file"):
            return ["Code mode: no program yet - use Code > Generate code"]
        return [f"{d['file']} {p}" for p in d.get("problems") or []]
