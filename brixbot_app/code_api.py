"""What a Code mode program imports: `from brixbot import *`.

A program declares the whole project - hub components, sockets with their
schemas, app components - and the app's behaviour as callbacks:

    hub = Hub()
    app = App()
    ledSocket = Socket("LEDS0")
    ledGreen = Led('G', hwSlot=0)
    switchA = Switch('A')

    ledOnSchema = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,
            [VariableType("id", VariableType.Type.CHAR)], [VariableType("cmd", VariableType.Type.CHAR, "1")])
    ledOnSchema.addHubAction(ledGreen.on, when={"id": 'G'})    # what the hub does with it
    ledSocket.addSchema(ledOnSchema)
    ledGreen.setSchema("on", ledOnSchema)                       # ledGreen.on() in the app sends it

    def switchA_onChange(id, on):
        if on:
            ledGreen.on()
    switchA.setOnChange(switchA_onChange)

    hub.addComponent(ledGreen)
    app.addComponent(switchA)

The hub only runs what its config says, so hub behaviour is declared, not
written as Python: addHubAction (a schema arrives -> a hub command),
sendOnHubEvent (a hub event -> the hub sends a schema) and onHubEvent (a hub
event -> a hub command). modes/code.py turns the declarations into the
project's hub, sockets and app parts; code_runtime.py runs the callbacks.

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
        self.hubActions: list[tuple] = []           # (HubCommand, args, when)
        self.hubSources: list[tuple] = []           # (HubComponent, event name)
        self.handlers: list[Callable] = []

    @property
    def fields(self) -> list[VariableType]:
        """The fields that carry values: common args, then args (not the constants)."""
        return self.commonArgs + self.args

    def field(self, name: str) -> int | None:
        return next((i for i, f in enumerate(self.fields) if f.name == name), None)

    def _need(self, direction: str, what: str) -> None:
        if self.direction != direction:
            raise CodeError(f"schema {self.name!r}: {what} needs a {direction.upper()} schema")

    def addHubAction(self, command: "HubCommand", *args, when: dict | None = None) -> None:
        """When this schema reaches the hub, run a hub command. An arg naming one of the
        schema's fields passes that field's value; any other value is passed as it is.
        when={"field": value, ...}: only if every field equals its value."""
        self._need(Schema.Direction.APP_TO_HUB, "addHubAction")
        if not isinstance(command, HubCommand):
            raise CodeError(f"schema {self.name!r}: addHubAction takes a hub component's command, "
                            "e.g. ledGreen.on")
        command.check_args(len(args))
        for key in when or {}:
            if self.field(key) is None:
                raise CodeError(f"schema {self.name!r}: when= names no field {key!r}")
        self.hubActions.append((command, args, dict(when or {})))

    def sendOnHubEvent(self, component: "HubComponent", event: str) -> None:
        """The hub sends this schema when the component's event happens. Each field takes
        the event's value of the same name; a field "id" not in the event takes the
        component's id."""
        self._need(Schema.Direction.HUB_TO_APP, "sendOnHubEvent")
        if not isinstance(component, HubComponent):
            raise CodeError(f"schema {self.name!r}: sendOnHubEvent takes a hub component")
        component.event_spec(event)
        self.hubSources.append((component, event))

    def addHandler(self, fn: Callable) -> None:
        """Call fn(*field values) in the app when this schema arrives from the hub."""
        self._need(Schema.Direction.HUB_TO_APP, "addHandler")
        if not callable(fn):
            raise CodeError(f"schema {self.name!r}: addHandler takes a function")
        self.handlers.append(fn)

    def __repr__(self) -> str:
        return f"<Schema {self.name}>"


class Socket:
    Schema = Schema

    def __init__(self, protocol: str, rollCode: int = 0):
        if not isinstance(protocol, str) or len(protocol) != 5:
            raise CodeError(f"socket protocol {protocol!r}: five chars, e.g. 'LEDS0'")
        self.protocol, self.rollCode = protocol, rollCode
        self.schemas: list[Schema] = []
        self._ctx = _current()
        if any(s.protocol == protocol for s in self._ctx.sockets):
            raise CodeError(f"two sockets {protocol}")
        self._ctx.sockets.append(self)

    @property
    def commonArgs(self) -> list[VariableType]:
        return self.schemas[0].commonArgs if self.schemas else []

    def addSchema(self, schema: Schema) -> None:
        if not isinstance(schema, Schema):
            raise CodeError(f"{self.protocol}: addSchema takes a Socket.Schema")
        if schema.socket is not None:
            raise CodeError(f"schema {schema.name!r} is already in socket {schema.socket.protocol}")
        if self.schemas:
            first = self.schemas[0].commonArgs
            if len(first) != len(schema.commonArgs) or not all(a.same(b) for a, b in zip(first, schema.commonArgs)):
                raise CodeError(f"{self.protocol}: schema {schema.name!r} has other common args than "
                                f"{self.schemas[0].name!r} (a socket's schemas share them)")
        schema.socket = self
        self.schemas.append(schema)

    def write(self, schema: Schema, ack: bool = False, *values) -> None:
        """Send an APP_TO_HUB schema: values for its common args, then its args."""
        if schema.socket is not self:
            raise CodeError(f"schema {schema.name!r} is not in socket {self.protocol}")
        schema._need(Schema.Direction.APP_TO_HUB, "write")
        if len(values) != len(schema.fields):
            names = ", ".join(f.name for f in schema.fields) or "none"
            raise CodeError(f"{self.protocol} {schema.name}: write takes {len(schema.fields)} value(s) ({names}), "
                            f"got {len(values)}")
        self._ctx.need_runtime("write").write(self, schema, bool(ack), list(values))

    def __repr__(self) -> str:
        return f"<Socket {self.protocol}>"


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
    """A hub component's command (ledGreen.on): a reference for addHubAction /
    onHubEvent, and callable in the app when setSchema gave it a schema."""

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
            raise CodeError(f"{self.component!r}.{self.name}(): no schema - call "
                            f"setSchema({self.name!r}, <an APP_TO_HUB schema>) first")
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


class HubComponent(Component):
    SIDE = "hub"

    def __init__(self, id: str, hwSlot: int | None = None, **args):
        super().__init__(id, **args)
        self.hwSlot = hwSlot
        self.schemas: dict[str, Schema] = {}
        self.hubEvents: list[tuple] = []            # (event name, HubCommand, args)
        for k in self.SPEC.commands:
            setattr(self, k.name, HubCommand(self, k))

    def setSchema(self, command: str, schema: Schema) -> None:
        """component.<command>(...) in the app sends this APP_TO_HUB schema."""
        if not isinstance(getattr(self, command, None), HubCommand):
            raise CodeError(f"{self!r} has no command {command!r}")
        if not isinstance(schema, Schema):
            raise CodeError(f"{self!r}.setSchema: a Socket.Schema, got {schema!r}")
        schema._need(Schema.Direction.APP_TO_HUB, "setSchema")
        self.schemas[command] = schema

    def onHubEvent(self, event: str, command: HubCommand, *args) -> None:
        """On the hub: when this component's event happens, run a hub command. An arg
        naming one of the event's values passes it; any other value is passed as it is."""
        self.event_spec(event)
        if not isinstance(command, HubCommand):
            raise CodeError(f"{self!r}.onHubEvent takes a hub component's command, e.g. ledGreen.on")
        command.check_args(len(args))
        self.hubEvents.append((event, command, args))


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


def _app_event(event: str) -> Callable:
    def set_on(self, fn: Callable) -> None:
        AppComponent.onEvent(self, event, fn)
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
                    f = _app_event(ev.name)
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


__all__ = ["App", "CodeError", "Hub", "Socket", "VariableType", "after", "cancel", "every", "log",
           *COMPONENT_CLASSES]
