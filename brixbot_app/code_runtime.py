"""Runs a Code mode program (code_api.Program) inside the app.

CodeRun(data, app_program, path) loads the user's file as a fresh module,
creates its Program subclass and gives it:
  - self.hub.<comp>: one method per hub command (snake_case); a call encodes
    the args into the command's generated CODE0 schema and sends it;
  - self.app.<comp>: one method per app command; a call runs the command on
    the app component model at once (the view updates) and returns its value;
  - after / every / cancel / log.
start() hooks the app Program: its event_hook calls on_app_<comp>_<event>,
its frame_hook calls on_hub_<comp>_<event> for the generated CODE1 schemas
and on_message() for the user's own sockets. tick(now_ms) runs due timers.

A handler that raises is reported through `error` (with its line in the
user's file) and the run goes on. Everything here runs on the GUI thread.

No Qt.
"""

from __future__ import annotations

import importlib.util
import itertools
import sys
import traceback
from pathlib import Path
from typing import Callable

from . import code_api
from .code_api import CodeError, Components
from .engine import errors as E
from .engine.builder import make_fixed, set_value
from .engine.runtime import Command, Component, Program as AppProgram
from .engine.specs import APP_SPECS, HUB_SPECS, NONE, VARIADIC, CommandSpec
from .engine.variable import Variable
from .modes import code as C
from .modes.base import is_generated

_module_ids = itertools.count(1)


def load_program_class(path: Path) -> type[code_api.Program]:
    """Import the file as a new module and return its Program subclass."""
    if "brixbot" not in sys.modules:            # the import name, even without pip install -e
        sys.modules["brixbot"] = code_api
    name = f"brixbot_user_{next(_module_ids)}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise CodeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    classes = [v for v in vars(module).values()
               if isinstance(v, type) and issubclass(v, code_api.Program) and v is not code_api.Program
               and v.__module__ == name]
    if not classes:
        raise CodeError(f"{path.name} has no class deriving from brixbot.Program")
    return classes[0]


def _arg(spec_cmd: CommandSpec, i: int, value) -> Variable:
    try:
        if i < len(spec_cmd.in_types):
            v = Variable(spec_cmd.in_types[i])
            set_value(v, value)
            return v
        return make_fixed(value)
    except E.BuildError as exc:
        raise CodeError(f"{spec_cmd.name}: {exc.detail}") from None


class _Proxy:
    def __init__(self, name: str, side: str):
        self._name = name
        self._side = side

    def __repr__(self) -> str:
        return f"<{self._side} {self._name}>"


class CodeRun:
    def __init__(self, data: dict, app: AppProgram, path: Path,
                 log: Callable[[str], None], error: Callable[[str], None]):
        self.data, self.app_program, self.path = data, app, Path(path)
        self.log, self.error = log, error
        self.program: code_api.Program | None = None
        self._timers: dict[int, list] = {}          # id -> [due_ms, period_ms or 0, fn]
        self._timer_ids = itertools.count(1)
        self._now = 0
        self._to_hub: dict[tuple[str, str, str], tuple[str, int]] = {}    # (type, id, cmd) -> (protocol, schema)
        self._from_hub: dict[tuple[str, int], tuple[str, str, str]] = {}  # (protocol, schema) -> (type, id, event)
        for s in data.get("sockets") or []:
            if not is_generated(s):
                continue
            for si, sc in enumerate(s.get("schemas") or []):
                mark = sc.get(C.MARK) if isinstance(sc, dict) else None
                if isinstance(mark, list) and len(mark) == 3:
                    if s.get("protocol") == C.TO_HUB or sc.get("functions"):
                        self._to_hub[tuple(mark)] = (s["protocol"], si)
                    else:
                        self._from_hub[(s["protocol"], si)] = tuple(mark)

    # ---------------------------------------------------------------- load
    def load(self) -> None:
        cls = load_program_class(self.path)
        prog = cls()
        prog.hub = Components("hub", {C.comp_name(c): self._hub_proxy(c) for c in C._comps(self.data, "hub")})
        prog.app = Components("app", {f"{m.type_name}{m.id}": self._app_proxy(m)
                                      for m in self.app_program.components})
        prog._after = self._add_timer
        prog._cancel = lambda tid: self._timers.pop(tid, None)
        prog._log = self.log
        self.program = prog

    def _hub_proxy(self, c: dict) -> _Proxy:
        proxy = _Proxy(C.comp_name(c), "hub")
        for k in HUB_SPECS[c["type"]].commands:
            if k.ret_type == NONE:
                setattr(proxy, C.snake(k.name), self._hub_command(c, k))
        return proxy

    def _hub_command(self, c: dict, k: CommandSpec) -> Callable:
        key = (c["type"], str(c["id"]), k.name)
        label = f"hub.{C.comp_name(c)}.{C.snake(k.name)}"

        def call(*values):
            target = self._to_hub.get(key)
            if target is None:
                raise CodeError(f"{label}() is not in the hub config: call it as self.{label}(...) "
                                "so the app finds it, then Load")
            n = max(k.num_in, 0)
            if len(values) != n:
                raise CodeError(f"{label}() takes {n} value(s), got {len(values)}")
            protocol, si = target
            sock = self.app_program.sockets[protocol]
            fields = sock.fields(si)[len(sock.common_args) + len(sock.schemas[si].constant_args):]
            args = []
            for f, value in zip(fields, values):
                v = Variable(f.type)
                try:
                    set_value(v, value)
                except E.BuildError as exc:
                    raise CodeError(f"{label}(): {exc.detail}") from None
                args.append(v)
            if self.app_program.send_message(sock, si, args) != E.OK:
                raise CodeError(f"{label}(): cannot send {values}")
        call.__name__ = C.snake(k.name)
        return call

    def _app_proxy(self, model: Component) -> _Proxy:
        proxy = _Proxy(f"{model.type_name}{model.id}", "app")
        spec = APP_SPECS.get(model.type_name)
        for k in spec.commands if spec else ():
            setattr(proxy, C.snake(k.name), self._app_command(model, k))
        return proxy

    def _app_command(self, model: Component, k: CommandSpec) -> Callable:
        label = f"app.{model.type_name}{model.id}.{C.snake(k.name)}"

        def call(*values):
            if k.num_in != VARIADIC and len(values) != max(k.num_in, 0):
                raise CodeError(f"{label}() takes {max(k.num_in, 0)} value(s), got {len(values)}")
            cmd = Command()
            cmd.component, cmd.command_id, cmd.program = model, k.id, self.app_program
            cmd.in_args = [_arg(k, i, v) for i, v in enumerate(values)]
            cmd.ret_arg = Variable(NONE)
            err = cmd.execute()
            if err != E.OK:
                raise CodeError(f"{label}(): {E.ERROR_NAMES.get(err, err)}")
            return cmd.ret_arg.value if k.ret_type != NONE else None
        call.__name__ = C.snake(k.name)
        return call

    # ---------------------------------------------------------------- run
    def start(self, now_ms: int) -> None:
        self._now = now_ms
        self.app_program.event_hook = self._on_event
        self.app_program.frame_hook = self._on_frame
        self._call("on_start")

    def stop(self) -> None:
        self._call("on_stop")
        self._timers.clear()
        if self.app_program.event_hook == self._on_event:
            self.app_program.event_hook = None
        if self.app_program.frame_hook == self._on_frame:
            self.app_program.frame_hook = None

    def tick(self, now_ms: int) -> None:
        self._now = now_ms
        for tid, t in sorted(self._timers.items(), key=lambda kv: kv[1][0]):
            if tid not in self._timers or t[0] > now_ms:
                continue
            if t[1]:
                t[0] = max(t[0] + t[1], now_ms)
            else:
                del self._timers[tid]
            self._run(t[2], "timer")

    def _add_timer(self, ms: int, fn: Callable[[], None], repeat: bool) -> int:
        tid = next(self._timer_ids)
        self._timers[tid] = [self._now + ms, ms if repeat else 0, fn]
        return tid

    def _on_event(self, comp: Component, event_id: int, outs: list[Variable]) -> None:
        spec = APP_SPECS.get(comp.type_name)
        ev = spec.event(event_id) if spec else None
        if ev is None:
            return
        name = f"on_app_{comp.type_name}{comp.id}_{C.snake(ev.name)}"
        self._call(name, *[outs[i].value for i, _ in C.event_args(ev) if i < len(outs)])

    def _on_frame(self, protocol: str, si: int, fields: list[Variable]) -> None:
        sock = self.app_program.sockets.get(protocol)
        if sock is None:
            return
        values = [f.value for f in fields[len(sock.common_args) + len(sock.schemas[si].constant_args):]]
        mark = self._from_hub.get((protocol, si))
        if mark is not None:
            self._call(f"on_hub_{mark[0]}{mark[1]}_{C.snake(mark[2])}", *values)
        elif not any(protocol == p for p, _ in self._to_hub.values()):
            self._call("on_message", protocol, si, values)

    # ---------------------------------------------------------------- errors
    def _call(self, name: str, *args) -> None:
        fn = getattr(self.program, name, None)
        if callable(fn):
            self._run(lambda: fn(*args), name)

    def _run(self, fn: Callable[[], None], what: str) -> None:
        try:
            fn()
        except Exception as exc:                    # the user's code: report, keep running
            where = ""
            for fr in reversed(traceback.extract_tb(exc.__traceback__)):
                if Path(fr.filename).resolve() == self.path.resolve():
                    where = f" (line {fr.lineno})"
                    break
            self.error(f"{self.path.name} {what}{where}: {type(exc).__name__}: {exc}")
