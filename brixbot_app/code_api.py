"""What a Code mode program sees: `from brixbot import Program`.

    from brixbot import Program

    class Robot(Program):
        def on_start(self):
            self.every(500, self.blink)
        def blink(self):
            self.app.indicatorA.set(not self.app.indicatorA.get())
        def on_app_percentDialA_change(self, value):
            self.hub.motorA.set_percent(value)
            self.hub.motorA.set_direction("F")
        def on_hub_buttonA_press(self):
            self.log("pressed")

self.hub.<type><id> and self.app.<type><id> are the project's components;
their methods are the component's commands in snake_case. Hub commands are
sent to the hub (they cannot return a value); app commands run at once and
return theirs. Handlers are on_<hub|app>_<component>_<event>(self, values...)
- see modes/code.py for the names.

Everything runs on the app's GUI thread: handlers must return quickly (no
time.sleep); use after() / every() for anything later or repeated.

The runtime (code_runtime.py) fills in hub / app and the timer and log
functions; this module holds no app state, so an outside IDE can import it
(as the `brixbot` package) for completion.
"""

from __future__ import annotations

from typing import Any, Callable


class CodeError(Exception):
    """A command failed (bad value, or the hub could not be reached)."""


class Components:
    """self.hub / self.app: the components by name (e.g. self.hub.motorA)."""

    def __init__(self, side: str, items: dict[str, Any] | None = None):
        self._side = side
        self._items = dict(items or {})

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._items[name]
        except KeyError:
            raise AttributeError(f"no {self._side} component {name} (have: {', '.join(self._items) or 'none'})") \
                from None

    def __iter__(self):
        return iter(self._items.values())

    def __dir__(self):
        return list(self._items)


class Program:
    """Base class of a Code mode program. Override on_start / on_stop and the
    handlers you need; call the helpers below."""

    hub: Components
    app: Components

    def __init__(self) -> None:
        self.hub = Components("hub")
        self.app = Components("app")
        self._after: Callable[[int, Callable[[], None], bool], int] | None = None
        self._cancel: Callable[[int], None] | None = None
        self._log: Callable[[str], None] = print

    def on_start(self) -> None:
        """Called once when Run starts (the app side is running, the hub starts next)."""

    def on_stop(self) -> None:
        """Called when Run stops."""

    def on_message(self, protocol: str, schema: int, values: list) -> None:
        """Called for every message received on a socket you added yourself."""

    # ---------------------------------------------------------------- helpers
    def after(self, ms: int, fn: Callable[[], None]) -> int:
        """Call fn once, ms milliseconds from now. Returns a timer id for cancel()."""
        if self._after is None:
            raise CodeError("timers work only while running")
        return self._after(int(ms), fn, False)

    def every(self, ms: int, fn: Callable[[], None]) -> int:
        """Call fn every ms milliseconds until cancel() or Stop."""
        if self._after is None:
            raise CodeError("timers work only while running")
        return self._after(max(1, int(ms)), fn, True)

    def cancel(self, timer_id: int) -> None:
        if self._cancel is not None:
            self._cancel(timer_id)

    def log(self, *values) -> None:
        """Write to the app's log."""
        self._log(" ".join(str(v) for v in values))
