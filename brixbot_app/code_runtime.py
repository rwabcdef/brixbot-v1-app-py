"""Runs a Code mode program (code_api.py) inside the app.

CodeRun(app_program, path, log, error).load() executes the program file
again, in a run context bound to the built app side:
  - each declared Socket is the app's socket of that protocol, and each schema
    the one at its position (declare() serialised them in that order, so a
    mismatch means the file changed since: Load / Run again);
  - each app component is bound to its model: its commands run the model's
    command at once (the view updates) and return the value;
  - Socket.write / a hub component's command (its socket= or setSchema
    schema) send a message.
Hub handlers (socket.addHandler on an APP_TO_HUB schema, a hub component's
setOn<Event>) are compiled into the hub's config and never run here.
start() hooks the app Program: event_hook calls the app components'
callbacks (with the event's values, id first); frame_hook calls the handlers
of the schema that arrived (with its value fields). Then the setOnStart
callbacks run. tick(now_ms) runs due timers. The run's context stays current
until stop(), for log / after / every / cancel.

A callback that raises is reported through `error` (with its line in the
user's file) and the run goes on. Everything here runs on the GUI thread.

No Qt.
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Callable

from . import code_api as A
from .engine import errors as E
from .engine.builder import make_fixed, set_value
from .engine.runtime import Command, Component, Program as AppProgram
from .engine.specs import APP_SPECS, NONE, VARIADIC, CommandSpec
from .engine.variable import Variable
from .modes import code as C


def _arg(spec_cmd: CommandSpec, i: int, value) -> Variable:
    try:
        if i < len(spec_cmd.in_types):
            v = Variable(spec_cmd.in_types[i])
            set_value(v, value)
            return v
        return make_fixed(value)
    except E.BuildError as exc:
        raise A.CodeError(f"{spec_cmd.name}: {exc.detail}") from None


class CodeRun:
    def __init__(self, app: AppProgram, path: Path, log: Callable[[str], None], error: Callable[[str], None]):
        self.app_program, self.path = app, Path(path)
        self.log, self.error = log, error
        self.ctx: A.Context | None = None
        self._timers: dict[int, list] = {}          # id -> [due_ms, period_ms or 0, fn]
        self._timer_ids = itertools.count(1)
        self._now = 0
        self._schemas: dict[int, tuple] = {}        # id(schema) -> (SocketDef, index)
        self._handlers: dict[tuple[str, int], A.Schema] = {}
        self._by_model: dict[int, A.AppComponent] = {}

    # ---------------------------------------------------------------- load
    def load(self) -> None:
        """Execute the file and bind it to the app side. Raises on any problem."""
        ctx = A.Context(runtime=self, log=self.log)
        try:
            C.exec_program(self.path, ctx)
            self._bind(ctx)
        except BaseException:
            A.set_context(None)
            raise
        self.ctx = ctx                              # stays current until stop()

    def _bind(self, ctx: A.Context) -> None:
        changed = "- the program changed since the config was made: Load again"
        for s in ctx.sockets:
            sdef = self.app_program.sockets.get(s.protocol)
            if sdef is None or len(sdef.schemas) != len(s.schemas):
                raise A.CodeError(f"socket {s.protocol} is not in the app's config {changed}")
            for si, sc in enumerate(s.schemas):
                self._schemas[id(sc)] = (sdef, si)
                if sc.direction == A.Schema.Direction.HUB_TO_APP:
                    self._handlers[(s.protocol, si)] = sc
        for c in ctx.app.components if ctx.app else []:
            model = self.app_program.resolve(c.type, c.id)
            if model is None:
                raise A.CodeError(f"app {c.type} {c.id} is not in the app's config {changed}")
            c.model = model
            self._by_model[id(model)] = c

    # ---------------------------------------------------------------- called by code_api
    def write(self, sock: A.Socket, schema: A.Schema, ack: bool, values: list) -> None:
        sdef, si = self._schemas[id(schema)]
        fields = sdef.common_args + sdef.schemas[si].args
        args = []
        for f, fd, value in zip(fields, schema.fields, values):
            v = Variable(f.type)
            try:
                set_value(v, value)
            except E.BuildError as exc:
                raise A.CodeError(f"{sock.protocol} {schema.name} {fd.name}={value!r}: {exc.detail}") from None
            args.append(v)
        if self.app_program.send_message(sdef, si, args, ack=ack) != E.OK:
            raise A.CodeError(f"{sock.protocol} {schema.name}: cannot send {values}")

    def app_command(self, comp: A.AppComponent, k: CommandSpec, values: tuple):
        label = f"{comp!r}.{k.name}()"
        if comp.model is None:
            raise A.CodeError(f"{label}: the component is not added to the app")
        if k.num_in != VARIADIC and len(values) != max(k.num_in, 0):
            raise A.CodeError(f"{label} takes {max(k.num_in, 0)} value(s), got {len(values)}")
        cmd = Command()
        cmd.component, cmd.command_id, cmd.program = comp.model, k.id, self.app_program
        cmd.in_args = [_arg(k, i, v) for i, v in enumerate(values)]
        cmd.ret_arg = Variable(NONE)
        err = cmd.execute()
        if err != E.OK:
            raise A.CodeError(f"{label}: {E.ERROR_NAMES.get(err, err)}")
        return cmd.ret_arg.value if k.ret_type != NONE else None

    def add_timer(self, ms: int, fn: Callable[[], None], repeat: bool) -> int:
        tid = next(self._timer_ids)
        self._timers[tid] = [self._now + ms, ms if repeat else 0, fn]
        return tid

    def cancel_timer(self, tid: int) -> None:
        self._timers.pop(tid, None)

    # ---------------------------------------------------------------- run
    def start(self, now_ms: int) -> None:
        self._now = now_ms
        self.app_program.event_hook = self._on_event
        self.app_program.frame_hook = self._on_frame
        for fn in self.ctx.app.startCallbacks if self.ctx and self.ctx.app else []:
            self._run(fn)

    def stop(self) -> None:
        if self.ctx is None:
            return
        for fn in self.ctx.app.stopCallbacks if self.ctx.app else []:
            self._run(fn)
        self._timers.clear()
        if self.app_program.event_hook == self._on_event:
            self.app_program.event_hook = None
        if self.app_program.frame_hook == self._on_frame:
            self.app_program.frame_hook = None
        if A._ctx is self.ctx:
            A.set_context(None)
        self.ctx = None

    def tick(self, now_ms: int) -> None:
        self._now = now_ms
        for tid, t in sorted(self._timers.items(), key=lambda kv: kv[1][0]):
            if tid not in self._timers or t[0] > now_ms:
                continue
            if t[1]:
                t[0] = max(t[0] + t[1], now_ms)
            else:
                del self._timers[tid]
            self._run(t[2])

    def _on_event(self, model: Component, event_id: int, outs: list[Variable]) -> None:
        comp = self._by_model.get(id(model))
        spec = APP_SPECS.get(model.type_name)
        ev = spec.event(event_id) if spec else None
        if comp is None or ev is None:
            return
        values = [o.value for o in outs]
        for fn in comp.callbacks.get(ev.name, []):
            self._run(fn, *values)

    def _on_frame(self, protocol: str, si: int, fields: list[Variable]) -> None:
        schema = self._handlers.get((protocol, si))
        if schema is None:
            return
        nc = len(schema.commonArgs)
        values = [f.value for f in fields[:nc] + fields[nc + len(schema.constantArgs):]]
        for fn in schema.handlers:
            self._run(fn, *values)

    # ---------------------------------------------------------------- errors
    def _run(self, fn: Callable, *args) -> None:
        try:
            fn(*args)
        except (Exception, SystemExit) as exc:      # the user's code (sys.exit() too): report, keep running
            name = getattr(fn, "__name__", "callback")
            line = C.where(exc, self.path)[:-2]
            self.error(f"{self.path.name} {name}{f' ({line})' if line else ''}: {type(exc).__name__}: {exc}")
