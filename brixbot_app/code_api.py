"""What a Code mode program imports: `from brixbot import *`.

A program declares the whole project - sockets, hub components, app
components - and its behaviour, in three regions (see modes/code.py stub()):

    # region Common: what both sides use
    hub = Hub()
    app = App()
    ledsSocket = LedSocket("LEDS0")                 # or Socket("LEDS0", schemas=[...])
    ledA = Led('A', hwSlot=0, socket=ledsSocket)    # ledA.<command> -> the schema of that name
    hub.addComponent(ledA)
    buttonsSocket = ButtonSocket("BUTN0")
    buttonA = HubButton('A', socket=buttonsSocket, releaseActive=True)  # buttonA.send<Event> -> its schema
    hub.addComponent(buttonA)

    # region App: callbacks, run by the app in Python
    switchA = Switch('A')
    app.addComponent(switchA)
    def switchA_onChange(id, on):
        if on:
            ledA.on()                               # app: sends LEDS0 "on" with id 'A'
        else:
            ledA.off()
    switchA.setOnChange(switchA_onChange)

    # region Hub: handlers, compiled to hub functions (modes/code_hub.py)
    def ledA_onOn(id):
        if id == 'A':
            ledA.on()                               # hub: drives the led
    ledsSocket.addHandler("on", ledA_onOn)
    def buttonA_onPress(id):
        buttonA.sendPress()                         # hub: sends buttonsSocket "press" to the app
    buttonA.setOnPress(buttonA_onPress)

One object per component: a hub component's command called in an app
callback sends the schema its socket (or setSchema) gives it; the same call
in a hub handler is a hub command. In a hub handler, comp.send<Event>(...)
(buttonA.sendPress()) sends the schema named after that event to the app. Which side a handler runs on follows from
how it is registered: socket.addHandler for an APP_TO_HUB schema and a hub
component's setOn<Event> make hub handlers (compiled, never run in Python);
socket.addHandler for a HUB_TO_APP schema, an app component's setOn<Event>
and app.setOnStart / setOnStop make app callbacks.

Predefined sockets (LedSocket, MotorSocket, ButtonSocket, TimerSocket) are plain Sockets
built with fixed schemas, named after the component commands / events they
carry; a Socket made with your own schemas works the same way.

The file is executed twice: to declare (a callback is only stored) and to
run (the same objects, bound to the running app). One Context collects what
each execution creates; the run's Context stays current while it runs, for
log / after / every / cancel.

Component classes come from the spec tables, named after their type (Led,
Motor, Switch, PercentDial ...); hub and app types sharing a name are
HubButton / AppButton and HubTimer / AppTimer. Their methods are the spec's
command names (on, setPercent ...). Everything runs on the app's GUI thread:
callbacks must return quickly; use after() / every() for later work.

No Qt, and no app state outside the Context, so an outside IDE can import
it (as the `brixbot` package) for completion.
"""

from __future__ import annotations

from typing import Any, Callable

from .engine.specs import APP_SPECS, HUB_SPECS, NONE, VARIADIC, CommandSpec, ComponentSpec


class CodeError(Exception):
    """A declaration or a call that cannot work (reported with its line)."""


# ====================================================================== context
class Context:
    """What one execution of the program created (see the module docstring)."""

    def __init__(self, runtime=None, log: Callable[[str], None] | None = None):
        self.runtime = runtime              # code_runtime.CodeRun while running, None while declaring
        self.log = log or (lambda _text: None)
        self.hub: Hub | None = None
        self.app: App | None = None
        self.sockets: list[Socket] = []
        self.components: list[Component] = []

    def need_runtime(self, what: str):
        if self.runtime is None:
            raise CodeError(f"{what} works only while running (call it from a callback)")
        return self.runtime


_ctx: Context | None = None


def _current() -> Context:
    if _ctx is None:
        raise CodeError("brixbot objects are made by the program file the app runs")
    return _ctx


def set_context(ctx: Context | None) -> Context | None:
    """Make ctx current; returns the previous one (code_runtime / modes.code use this)."""
    global _ctx
    old, _ctx = _ctx, ctx
    return old


# ====================================================================== fields
class VariableType:
    """One field of a schema: VariableType("percent", VariableType.Type.UINT8).
    A constant field has a value; minLen / maxLen set a field's width."""

    class Type:
        UINT8 = "uint8"
        UINT16 = "uint16"
        INT8 = "int8"
        INT16 = "int16"
        FLOAT = "float"
        BOOL = "bool"
        CHAR = "char"
        STR10 = "str10"

    def __init__(self, name: str, type: str, value: Any = None, minLen: int | None = None,
                 maxLen: int | None = None):
        if type not in vars(VariableType.Type).values():
            raise CodeError(f"field {name!r}: unknown type {type!r} (use VariableType.Type.*)")
        self.name, self.type, self.value = name, type, value
        self.minLen, self.maxLen = minLen, maxLen

    def json(self, constant: bool = False) -> dict:
        j: dict = {"#name": self.name, "type": self.type}
        if constant:
            if self.value is None:
                raise CodeError(f"constant field {self.name!r} needs a value")
            j["value"] = self.value
        if self.minLen is not None:
            j["minLen"] = self.minLen
        if self.maxLen is not None:
            j["maxLen"] = self.maxLen
        return j

    def same(self, other: "VariableType") -> bool:
        return (self.name, self.type, self.minLen, self.maxLen) == (other.name, other.type, other.minLen,
                                                                    other.maxLen)

    def __repr__(self) -> str:
        return f"VariableType({self.name!r}, {self.type!r})"


# ====================================================================== sockets
class Schema:
    class Direction:
        APP_TO_HUB = "app_to_hub"
        HUB_TO_APP = "hub_to_app"

    def __init__(self, name: str, direction: str, commonArgs: list | None = None,
                 constantArgs: list | None = None, args: list | None = None, ack: bool = False):
        if direction not in (Schema.Direction.APP_TO_HUB, Schema.Direction.HUB_TO_APP):
            raise CodeError(f"schema {name!r}: direction must be Socket.Schema.Direction.APP_TO_HUB or HUB_TO_APP")
        self.name, self.direction, self.ack = name, direction, bool(ack)
        self.commonArgs = list(commonArgs or [])
        self.constantArgs = list(constantArgs or [])
        self.args = list(args or [])
        for f in self.commonArgs + self.constantArgs + self.args:
            if not isinstance(f, VariableType):
                raise CodeError(f"schema {name!r}: fields are VariableType(...), got {f!r}")
        self.socket: Socket | None = None
        self.handlers: list[Callable] = []
        self.description = ""                       # a predefined schema's one-line summary

    @property
    def fields(self) -> list[VariableType]:
        """The fields that carry values: common args, then args (not the constants)."""
        return self.commonArgs + self.args

    def field(self, name: str) -> int | None:
        return next((i for i, f in enumerate(self.fields) if f.name == name), None)

    def _need(self, direction: str, what: str) -> None:
        if self.direction != direction:
            raise CodeError(f"schema {self.name!r}: {what} needs a {direction.upper()} schema")

    def addHandler(self, fn: Callable) -> None:
        """When this schema arrives, call fn(*field values): on the hub for an APP_TO_HUB
        schema (fn is compiled to a hub function), in the app for a HUB_TO_APP one."""
        if not callable(fn):
            raise CodeError(f"schema {self.name!r}: addHandler takes a function")
        self.handlers.append(fn)

    def __repr__(self) -> str:
        return f"<Schema {self.name}>"


class Socket:
    """A socket and its schemas: Socket("LEDS0", schemas=[Socket.Schema(...), ...]),
    or addSchema() one at a time. The schemas share their common args."""
    Schema = Schema

    def __init__(self, protocol: str, schemas: list | None = None, rollCode: int = 0):
        if not isinstance(protocol, str) or len(protocol) != 5:
            raise CodeError(f"socket protocol {protocol!r}: five chars, e.g. 'LEDS0'")
        self.protocol, self.rollCode = protocol, rollCode
        self.schemas: list[Schema] = []
        self._ctx = _current()
        if any(s.protocol == protocol for s in self._ctx.sockets):
            raise CodeError(f"two sockets {protocol}")
        self._ctx.sockets.append(self)
        if schemas is not None and not isinstance(schemas, (list, tuple)):
            raise CodeError(f"{protocol}: schemas= takes a list of Socket.Schema")
        for sc in schemas or []:
            self.addSchema(sc)

    @property
    def commonArgs(self) -> list[VariableType]:
        return self.schemas[0].commonArgs if self.schemas else []

    def addSchema(self, schema: Schema) -> None:
        if not isinstance(schema, Schema):
            raise CodeError(f"{self.protocol}: addSchema takes a Socket.Schema, got {schema!r}")
        if schema.socket is not None:
            raise CodeError(f"schema {schema.name!r} is already in socket {schema.socket.protocol}")
        if any(sc.name == schema.name for sc in self.schemas):
            raise CodeError(f"{self.protocol}: two schemas {schema.name!r}")
        if self.schemas:
            first = self.schemas[0].commonArgs
            if len(first) != len(schema.commonArgs) or not all(a.same(b) for a, b in zip(first, schema.commonArgs)):
                raise CodeError(f"{self.protocol}: schema {schema.name!r} has other common args than "
                                f"{self.schemas[0].name!r} (a socket's schemas share them)")
        schema.socket = self
        self.schemas.append(schema)

    def schema(self, name: "str | Schema") -> Schema:
        """The schema of that name (a Schema of this socket is returned as it is)."""
        if isinstance(name, Schema):
            if name.socket is not self:
                raise CodeError(f"schema {name.name!r} is not in socket {self.protocol}")
            return name
        sc = next((sc for sc in self.schemas if sc.name == name), None)
        if sc is None:
            names = ", ".join(sc.name for sc in self.schemas) or "none"
            raise CodeError(f"{self.protocol} has no schema {name!r} (schemas: {names})")
        return sc

    def addHandler(self, schema: "str | Schema", fn: Callable) -> None:
        """When the schema arrives, call fn(*its value fields): a hub handler for an
        APP_TO_HUB schema (compiled to a hub function), an app callback for HUB_TO_APP."""
        self.schema(schema).addHandler(fn)

    def write(self, schema: "str | Schema", ack: bool = False, *values) -> None:
        """Send a schema: values for its common args, then its args. In the app an
        APP_TO_HUB schema; in a hub handler a HUB_TO_APP one (compiled)."""
        schema = self.schema(schema)
        schema._need(Schema.Direction.APP_TO_HUB, "write (in the app)")
        if len(values) != len(schema.fields):
            names = ", ".join(f.name for f in schema.fields) or "none"
            raise CodeError(f"{self.protocol} {schema.name}: write takes {len(schema.fields)} value(s) ({names}), "
                            f"got {len(values)}")
        self._ctx.need_runtime("write").write(self, schema, bool(ack), list(values))

    def __repr__(self) -> str:
        return f"<Socket {self.protocol}>"


def _id_field() -> VariableType:
    return VariableType("id", VariableType.Type.CHAR)


def _schemas(direction: str, rows) -> list[Schema]:
    """Schemas sharing the common arg "id": rows of (name, constant char, args,
    description); the description is what Generate code writes above the socket."""
    out = []
    for name, const, args, description in rows:
        sc = Schema(name, direction, [_id_field()], [VariableType("cmd", VariableType.Type.CHAR, const)], args)
        sc.description = description
        out.append(sc)
    return out


# LedSocket: one message per schema (payload: the fields in order)
#   on             app -> hub  id '1'                                  turn the led on
#   off            app -> hub  id '0'                                  turn the led off
#   flash          app -> hub  id 'F' onPeriods offPeriods numFlashes  flash it: on / off periods, number of flashes
#   flashComplete  hub -> app  id 'C'                                  a flash finished
class LedSocket(Socket):
    """Hub leds: on, off, flash (APP_TO_HUB), named after the led commands, and
    flashComplete (HUB_TO_APP), named after the led event."""

    def __init__(self, protocol: str = "LEDS0", rollCode: int = 0):
        u8 = VariableType.Type.UINT8
        super().__init__(protocol, _schemas(Schema.Direction.APP_TO_HUB, [
            ("on", "1", [], "turn the led on"),
            ("off", "0", [], "turn the led off"),
            ("flash", "F", [VariableType("onPeriods", u8), VariableType("offPeriods", u8),
                            VariableType("numFlashes", u8)], "flash it: on / off periods, number of flashes"),
        ]) + _schemas(Schema.Direction.HUB_TO_APP, [
            ("flashComplete", "C", [], "a flash finished"),
        ]), rollCode)


# MotorSocket: one message per schema (payload: the fields in order)
#   setPercent    app -> hub  id 'P' percent    set the speed, 0 - 100 %
#   setDirection  app -> hub  id 'D' direction  set the direction: 'F' forward, 'R' reverse, 'I' idle
class MotorSocket(Socket):
    """Hub motors: setPercent, setDirection (APP_TO_HUB), named after the motor commands."""

    def __init__(self, protocol: str = "MOTR0", rollCode: int = 0):
        super().__init__(protocol, _schemas(Schema.Direction.APP_TO_HUB, [
            ("setPercent", "P", [VariableType("percent", VariableType.Type.UINT8)], "set the speed, 0 - 100 %"),
            ("setDirection", "D", [VariableType("direction", VariableType.Type.CHAR)],
             "set the direction: 'F' forward, 'R' reverse, 'I' idle"),
        ]), rollCode)


# ButtonSocket: one message per schema (payload: the fields in order)
#   press      hub -> app  id 'P'              the button was pressed
#   release    hub -> app  id 'R' duration_mS  it was released, after duration_mS
#   longPress  hub -> app  id 'L'              it was held past its long-press time
class ButtonSocket(Socket):
    """Hub buttons: press, release, longPress (HUB_TO_APP), named after the button events."""

    def __init__(self, protocol: str = "BUTN0", rollCode: int = 0):
        super().__init__(protocol, _schemas(Schema.Direction.HUB_TO_APP, [
            ("press", "P", [], "the button was pressed"),
            ("release", "R", [VariableType("duration_mS", VariableType.Type.UINT16)],
             "it was released, after duration_mS"),
            ("longPress", "L", [], "it was held past its long-press time"),
        ]), rollCode)


# TimerSocket: one message per schema (payload: the fields in order)
#   start       app -> hub  id 'S'             start the timer
#   stop        app -> hub  id 'X'             stop it
#   setTimeout  app -> hub  id 'M' timeout_mS  set its timeout, in mS
#   timeout     hub -> app  id 'T'             the timer timed out
class TimerSocket(Socket):
    """Hub timers: start, stop, setTimeout (APP_TO_HUB), named after the timer
    commands, and timeout (HUB_TO_APP), named after the timer event."""

    def __init__(self, protocol: str = "TIMR0", rollCode: int = 0):
        super().__init__(protocol, _schemas(Schema.Direction.APP_TO_HUB, [
            ("start", "S", [], "start the timer"),
            ("stop", "X", [], "stop it"),
            ("setTimeout", "M", [VariableType("timeout_mS", VariableType.Type.UINT16)], "set its timeout, in mS"),
        ]) + _schemas(Schema.Direction.HUB_TO_APP, [
            ("timeout", "T", [], "the timer timed out"),
        ]), rollCode)


# the predefined socket of each hub component type (Generate code / Add)
PREDEFINED_SOCKETS: dict[str, type] = {"led": LedSocket, "motor": MotorSocket, "button": ButtonSocket,
                                       "timer": TimerSocket}


# ====================================================================== components
class Component:
    SIDE = ""
    SPEC: ComponentSpec

    def __init__(self, id: str, **args):
        if not isinstance(id, str) or len(id) != 1:
            raise CodeError(f"{type(self).__name__} id {id!r}: one char")
        unknown = [k for k in args if k not in self.SPEC.init_args and k != "hwSlot"]
        if unknown:
            known = ", ".join(self.SPEC.init_args) or "none"
            raise CodeError(f"{type(self).__name__}: no setting {', '.join(unknown)} (settings: {known})")
        self.id = id
        self.args = args
        self._ctx = _current()
        self._ctx.components.append(self)
        self.added = False

    @property
    def type(self) -> str:
        return self.SPEC.type_name

    def event_spec(self, event: str):
        ev = next((e for e in self.SPEC.events if e.name == event), None)
        if ev is None:
            names = ", ".join(e.name for e in self.SPEC.events) or "none"
            raise CodeError(f"{type(self).__name__} has no event {event!r} (events: {names})")
        return ev

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.id}>"


class HubCommand:
    """A hub component's command (ledA.on). Called in the app it sends the schema
    the component's socket (or setSchema) gives it; in a hub handler it is compiled
    to a hub command."""

    def __init__(self, component: "HubComponent", spec: CommandSpec):
        self.component, self.spec = component, spec

    @property
    def name(self) -> str:
        return self.spec.name

    def check_args(self, n: int) -> None:
        if self.spec.ret_type != NONE:
            raise CodeError(f"{self.component!r}.{self.name} returns a value, which the hub cannot use here")
        if self.spec.num_in != VARIADIC and n != self.spec.num_in:
            raise CodeError(f"{self.component!r}.{self.name} takes {self.spec.num_in} value(s), got {n}")

    def __call__(self, *values) -> None:
        schema = self.component.schemas.get(self.name)
        if schema is None:
            raise CodeError(f"{self.component!r}.{self.name}(): no schema - give the component a socket "
                            f"with a schema {self.name!r} (socket=...), or call "
                            f"setSchema({self.name!r}, <an APP_TO_HUB schema>)")
        it = iter(values)
        out = []
        for f in schema.fields:
            if f.name == "id":
                out.append(self.component.id)
            else:
                try:
                    out.append(next(it))
                except StopIteration:
                    raise CodeError(f"{self.component!r}.{self.name}(): too few values for "
                                    f"schema {schema.name!r}") from None
        if next(it, None) is not None:
            raise CodeError(f"{self.component!r}.{self.name}(): too many values for schema {schema.name!r}")
        schema.socket.write(schema, schema.ack, *out)

    def __repr__(self) -> str:
        return f"{self.component!r}.{self.name}"


class HubEvent:
    """A hub component's event, reported to the app (buttonA.sendPress): in a hub
    handler, comp.send<Event>(values...) is compiled to sending the event's schema
    (socket= or setSchema), its id field the component's id. It never runs in the app."""

    def __init__(self, component: "HubComponent", spec):
        self.component, self.spec = component, spec

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def method(self) -> str:
        return "send" + self.name[0].upper() + self.name[1:]

    def __call__(self, *values) -> None:
        raise CodeError(f"{self.component!r}.{self.method}() runs in a hub handler: it sends from the hub "
                        "to the app")

    def __repr__(self) -> str:
        return f"{self.component!r}.{self.method}"


class HubComponent(Component):
    SIDE = "hub"

    def __init__(self, id: str, hwSlot: int | None = None, socket: Socket | None = None, **args):
        super().__init__(id, **args)
        self.hwSlot = hwSlot
        self.socket = socket
        self.schemas: dict[str, Schema] = {}            # command -> APP_TO_HUB schema
        self.eventSchemas: dict[str, Schema] = {}       # event -> HUB_TO_APP schema
        self.handlers: dict[str, list[Callable]] = {}   # event name -> hub handlers
        for k in self.SPEC.commands:
            setattr(self, k.name, HubCommand(self, k))
        for ev in self.SPEC.events:
            e = HubEvent(self, ev)
            setattr(self, e.method, e)
        if socket is not None:
            if not isinstance(socket, Socket):
                raise CodeError(f"{self!r}: socket= takes a Socket, got {socket!r}")
            events = {ev.name for ev in self.SPEC.events}
            for sc in socket.schemas:                   # commands / events map to the schemas of their name
                if sc.direction == Schema.Direction.APP_TO_HUB and isinstance(getattr(self, sc.name, None),
                                                                              HubCommand):
                    self.schemas[sc.name] = sc
                elif sc.direction == Schema.Direction.HUB_TO_APP and sc.name in events:
                    self.eventSchemas[sc.name] = sc

    def setSchema(self, name: str, schema: Schema) -> None:
        """A command: component.<command>(...) in the app sends this APP_TO_HUB schema.
        An event: component.send<Event>(...) in a hub handler sends this HUB_TO_APP one."""
        if not isinstance(schema, Schema):
            raise CodeError(f"{self!r}.setSchema: a Socket.Schema, got {schema!r}")
        if isinstance(getattr(self, name, None), HubCommand):
            schema._need(Schema.Direction.APP_TO_HUB, f"setSchema({name!r}) (a command)")
            self.schemas[name] = schema
        elif any(ev.name == name for ev in self.SPEC.events):
            schema._need(Schema.Direction.HUB_TO_APP, f"setSchema({name!r}) (an event)")
            self.eventSchemas[name] = schema
        else:
            cmds = ", ".join(k.name for k in self.SPEC.commands) or "none"
            evs = ", ".join(ev.name for ev in self.SPEC.events) or "none"
            raise CodeError(f"{self!r} has no command or event {name!r} (commands: {cmds}; events: {evs})")

    def onEvent(self, event: str, fn: Callable) -> None:
        """On the hub: when the event happens, run fn(*event values) - a hub handler,
        compiled to a hub function (setOn<Event> does the same)."""
        self.event_spec(event)
        if not callable(fn):
            raise CodeError(f"{self!r}: a handler must be a function")
        self.handlers.setdefault(event, []).append(fn)


class AppComponent(Component):
    SIDE = "app"

    def __init__(self, id: str, **args):
        super().__init__(id, **args)
        self.callbacks: dict[str, list[Callable]] = {}
        self.model = None                           # the running model (code_runtime)

    def onEvent(self, event: str, fn: Callable) -> None:
        """Call fn(id, *values) when the event happens (setOn<Event> does the same)."""
        self.event_spec(event)
        if not callable(fn):
            raise CodeError(f"{self!r}: a callback must be a function")
        self.callbacks.setdefault(event, []).append(fn)


def _app_command(spec: CommandSpec) -> Callable:
    def call(self, *values):
        return self._ctx.need_runtime(f"{self!r}.{spec.name}()").app_command(self, spec, values)
    call.__name__ = spec.name
    return call


def _set_on(event: str) -> Callable:
    def set_on(self, fn: Callable) -> None:
        self.onEvent(event, fn)
    set_on.__name__ = "setOn" + event[0].upper() + event[1:]
    return set_on


def _class_name(type_name: str) -> str:
    return type_name[0].upper() + type_name[1:]


def _make_classes() -> dict[str, type]:
    out: dict[str, type] = {}
    shared = set(HUB_SPECS) & set(APP_SPECS)
    for side, specs, base in (("hub", HUB_SPECS, HubComponent), ("app", APP_SPECS, AppComponent)):
        for t, spec in specs.items():
            plain = _class_name(t)
            name = (side.capitalize() + plain) if t in shared else plain
            body: dict[str, Any] = {"SPEC": spec, "__doc__": f"{side} {t}"}
            if side == "app":
                for k in spec.commands:
                    body[k.name] = _app_command(k)
            for ev in spec.events:
                f = _set_on(ev.name)
                body[f.__name__] = f
            out[name] = type(name, (base,), body)
    return out


COMPONENT_CLASSES = _make_classes()
globals().update(COMPONENT_CLASSES)


def class_for(side: str, type_name: str) -> str:
    """The class name of a component type (Led, HubButton, Switch ...)."""
    shared = set(HUB_SPECS) & set(APP_SPECS)
    return (side.capitalize() if type_name in shared else "") + _class_name(type_name)


# ====================================================================== hub / app
class Hub:
    def __init__(self):
        self._ctx = _current()
        if self._ctx.hub is not None:
            raise CodeError("only one Hub()")
        self._ctx.hub = self
        self.components: list[HubComponent] = []

    def addComponent(self, component: HubComponent) -> None:
        if not isinstance(component, HubComponent):
            raise CodeError(f"hub.addComponent: {component!r} is not a hub component")
        _add(self.components, component)


class App:
    def __init__(self):
        self._ctx = _current()
        if self._ctx.app is not None:
            raise CodeError("only one App()")
        self._ctx.app = self
        self.components: list[AppComponent] = []
        self.startCallbacks: list[Callable] = []
        self.stopCallbacks: list[Callable] = []

    def addComponent(self, component: AppComponent) -> None:
        if not isinstance(component, AppComponent):
            raise CodeError(f"app.addComponent: {component!r} is not an app component")
        _add(self.components, component)

    def setOnStart(self, fn: Callable[[], None]) -> None:
        """Call fn() when Run starts (the app side runs; the hub starts next)."""
        self.startCallbacks.append(fn)

    def setOnStop(self, fn: Callable[[], None]) -> None:
        self.stopCallbacks.append(fn)


def _add(lst: list, component: Component) -> None:
    if component.added:
        raise CodeError(f"{component!r} is added twice")
    if any(c.type == component.type and c.id == component.id for c in lst):
        raise CodeError(f"two {component.type} components with id {component.id!r}")
    component.added = True
    lst.append(component)


# ====================================================================== helpers
def log(*values) -> None:
    """Write to the app's log."""
    _current().log(" ".join(str(v) for v in values))


def after(ms: int, fn: Callable[[], None]) -> int:
    """Call fn once, ms milliseconds from now. Returns a timer id for cancel()."""
    return _current().need_runtime("after()").add_timer(int(ms), fn, False)


def every(ms: int, fn: Callable[[], None]) -> int:
    """Call fn every ms milliseconds until cancel() or Stop."""
    return _current().need_runtime("every()").add_timer(max(1, int(ms)), fn, True)


def cancel(timer_id: int) -> None:
    rt = _current().runtime
    if rt is not None:
        rt.cancel_timer(timer_id)


__all__ = ["App", "ButtonSocket", "CodeError", "Hub", "LedSocket", "MotorSocket", "Socket", "TimerSocket", "VariableType",
           "after", "cancel", "every", "log",
           *COMPONENT_CLASSES]
