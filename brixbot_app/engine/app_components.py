"""The PC app's own components (models only - no Qt).

Each model holds its state, runs its commands and raises its events. Views
(gui/app_widgets.py) call the user_* methods on user input and observe the
model through add_observer(). Commands never raise events: only user input
and time do, so a function setting a dial cannot loop back into itself.

Commands / events are listed in specs.APP_SPECS.
"""

from __future__ import annotations

import time
from typing import Callable

from . import errors as E
from .runtime import Command, Component
from .specs import ComponentSpec
from .variable import BOOL, CHAR, UINT8, UINT16, Variable

LED_PERIOD_MS = 250


def now_ms() -> int:
    return int(time.monotonic() * 1000)


_TRUE = ("true", "on", "1", "yes")
_FALSE = ("false", "off", "0", "no", "")


def bool_arg(c, key: str, default: bool) -> bool:
    """A true / false setting. Accepts JSON true / false, 1 / 0 and the words
    true / false, on / off, yes / no; anything else is a config error (a plain
    bool() would read the text "off" as true)."""
    v = c.init_arg(key, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in _TRUE + _FALSE:
        return v.strip().lower() in _TRUE
    raise E.BuildError(E.BAD_VALUE, f"{key} {v!r}: use true or false")


def int_arg(c, key: str, default: int) -> int:
    v = c.init_arg(key, default)
    try:
        if isinstance(v, bool):
            raise ValueError
        if isinstance(v, float) and not v.is_integer():
            raise ValueError
        return int(v)
    except (TypeError, ValueError):
        raise E.BuildError(E.BAD_VALUE, f"{key} {v!r}: use a whole number") from None

class AppComponent(Component):
    def __init__(self, spec: ComponentSpec, cid: str, cfg: dict):
        super().__init__(spec, cid, cfg)
        self._observers: list[Callable[[], None]] = []

    def add_observer(self, fn: Callable[[], None]) -> None:
        self._observers.append(fn)

    def remove_observer(self, fn: Callable[[], None]) -> None:
        if fn in self._observers:
            self._observers.remove(fn)

    def notify(self) -> None:
        for fn in list(self._observers):
            fn()


class DialModel(AppComponent):
    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.min = int_arg(self, "min", 0)
        self.max = int_arg(self, "max", 100)
        self.value = max(self.min, min(self.max, int_arg(self, "value", self.min)))

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            self.value = max(self.min, min(self.max, cmd.in_int(0)))
            self.notify()
        elif cmd.command_id == 2:
            cmd.set_ret(self.value, UINT8)
        else:
            return E.BAD_COMMAND
        return E.OK

    def user_change(self, value: int) -> None:
        self.value = max(self.min, min(self.max, int(value)))
        self.notify()
        self.emit(1, [self.id_var(), Variable(UINT8, self.value & 0xFF)])


class PercentDialModel(DialModel):
    """A dial fixed at 0 - 100 (%), e.g. for a motor's duty cycle. Only its
    start value is a setting; min / max args, if any, are ignored."""

    MIN, MAX = 0, 100

    def __init__(self, spec, cid, cfg):
        AppComponent.__init__(self, spec, cid, cfg)
        self.min, self.max = self.MIN, self.MAX
        self.value = max(self.min, min(self.max, int_arg(self, "value", self.min)))


class SwitchModel(AppComponent):
    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.on = bool_arg(self, "value", False)
        self.on_text = str(self.init_arg("onText", "on"))
        self.off_text = str(self.init_arg("offText", "off"))

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            self.on = cmd.in_int(0) != 0
            self.notify()
        elif cmd.command_id == 2:
            cmd.set_ret(self.on, BOOL)
        else:
            return E.BAD_COMMAND
        return E.OK

    def user_set(self, on: bool) -> None:
        self.on = bool(on)
        self.notify()
        self.emit(1, [self.id_var(), Variable(BOOL, self.on)])


def parse_radio_buttons(text) -> list[tuple[str, str]]:
    """'F=forward, I=idle, R=reverse' -> [('F', 'forward'), ...]. Each item is a
    one-character value, optionally '=' and the button's text (default: the value).
    Raises BuildError (BAD_VALUE) on a bad or empty list or a repeated value."""
    if not isinstance(text, str) or not text.strip():
        raise E.BuildError(E.BAD_VALUE, "buttons: give e.g. F=forward, I=idle, R=reverse")
    out: list[tuple[str, str]] = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        value, sep, label = item.partition("=")
        value = value.strip()
        if len(value) != 1:
            raise E.BuildError(E.BAD_VALUE, f"buttons: {item!r} - the value before '=' must be one character")
        if any(v == value for v, _ in out):
            raise E.BuildError(E.BAD_VALUE, f"buttons: value {value!r} is used twice")
        out.append((value, label.strip() if sep and label.strip() else value))
    if not out:
        raise E.BuildError(E.BAD_VALUE, "buttons: no buttons")
    return out


class RadioModel(AppComponent):
    """A group of radio buttons; the group's value is the chosen button's char."""

    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.buttons = parse_radio_buttons(self.init_arg("buttons", "A=A, B=B"))
        values = [v for v, _ in self.buttons]
        start = self.init_arg("value", values[0])
        if isinstance(start, int) and not isinstance(start, bool):
            start = str(start)                  # a digit value, read as a number by the editor
        if start not in values:
            raise E.BuildError(E.BAD_VALUE, f"value {start!r}: not one of the buttons ({', '.join(values)})")
        self.value = start

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            if not cmd.in_args:
                return E.BAD_COMMAND
            a = cmd.in_args[0]
            v = a.value if a.type == CHAR else chr(a.get_int() & 0xFF)
            if all(v != b for b, _ in self.buttons):
                return E.RUNTIME
            self.value = v
            self.notify()
        elif cmd.command_id == 2:
            cmd.set_ret(self.value, CHAR)
        else:
            return E.BAD_COMMAND
        return E.OK

    def user_select(self, value: str) -> None:
        if value == self.value or all(value != b for b, _ in self.buttons):
            return
        self.value = value
        self.notify()
        self.emit(1, [self.id_var(), Variable(CHAR, self.value)])


class ButtonModel(AppComponent):
    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.text = str(self.init_arg("text", self.name))
        self.pressed = False
        self._press_ms = 0

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            cmd.set_ret(self.pressed, BOOL)
            return E.OK
        return E.BAD_COMMAND

    def user_press(self) -> None:
        self.pressed = True
        self._press_ms = now_ms()
        self.notify()
        self.emit(1, [self.id_var()])

    def user_release(self) -> None:
        if not self.pressed:
            return
        self.pressed = False
        duration = min(now_ms() - self._press_ms, 65535)
        self.notify()
        self.emit(2, [self.id_var(), Variable(UINT16, duration)])


class LedModel(AppComponent):
    """Same commands and timing as the hub's Led (250 ms periods)."""

    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.color = str(self.init_arg("color", "#2ecc40"))
        self.mode = 0          # 0 off, 1 on, 2 flashing
        self.lit = False
        self._on_p = self._off_p = 1
        self._num = 0
        self._count = 0
        self._next_ms = 0

    def execute(self, cmd: Command) -> int:
        cid = cmd.command_id
        if cid == 1:
            self._set(1, True)
        elif cid == 2:
            self._set(0, False)
        elif cid == 3:
            self._on_p = max(1, cmd.in_int(0))
            self._off_p = max(1, cmd.in_int(1))
            self._num = cmd.in_int(2)
            self._count = 0
            self._set(2, True)
            self._next_ms = now_ms() + self._on_p * LED_PERIOD_MS
        elif cid == 4:
            cmd.set_ret(self.mode, UINT8)
        else:
            return E.BAD_COMMAND
        return E.OK

    def _set(self, mode: int, lit: bool) -> None:
        self.mode, self.lit = mode, lit
        self.notify()

    def tick(self, now: int) -> None:
        if self.mode != 2 or now < self._next_ms:
            return
        if self.lit:
            self.lit = False
            self._count += 1
            self._next_ms = now + self._off_p * LED_PERIOD_MS
            if self._num and self._count >= self._num:
                self.mode = 0
                self.notify()
                self.emit(1)
                return
        else:
            self.lit = True
            self._next_ms = now + self._on_p * LED_PERIOD_MS
        self.notify()

    def stop(self) -> None:
        super().stop()
        self._set(0, False)


class DisplayModel(AppComponent):
    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.prefix = str(self.init_arg("prefix", ""))
        self.suffix = str(self.init_arg("suffix", ""))
        self.text = ""

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            self.text = cmd.in_args[0].display() if cmd.in_args else ""
        elif cmd.command_id == 2:
            self.text = ""
        else:
            return E.BAD_COMMAND
        self.notify()
        return E.OK


class LogModel(AppComponent):
    MAX_LINES = 500

    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.lines: list[str] = []

    def execute(self, cmd: Command) -> int:
        if cmd.command_id == 1:
            stamp = time.strftime("%H:%M:%S")
            self.lines.append(f"{stamp}  " + " ".join(v.display() for v in cmd.in_args))
            del self.lines[:-self.MAX_LINES]
        elif cmd.command_id == 2:
            self.lines.clear()
        else:
            return E.BAD_COMMAND
        self.notify()
        return E.OK


class TimerModel(AppComponent):
    def __init__(self, spec, cid, cfg):
        super().__init__(spec, cid, cfg)
        self.timeout_ms = int_arg(self, "timeout_mS", 1000)
        self.repeat = bool_arg(self, "repeat", False)
        self.auto_start = bool_arg(self, "autoStart", False)
        self.active = False
        self._due = 0

    def execute(self, cmd: Command) -> int:
        cid = cmd.command_id
        if cid == 1:
            self.active, self._due = True, now_ms() + self.timeout_ms
        elif cid == 2:
            self.active = False
        elif cid == 3:
            self.timeout_ms = cmd.in_int(0)
        elif cid == 4:
            cmd.set_ret(self.active, BOOL)
        else:
            return E.BAD_COMMAND
        self.notify()
        return E.OK

    def start(self) -> None:
        super().start()
        if self.auto_start:
            self.active, self._due = True, now_ms() + self.timeout_ms
            self.notify()

    def stop(self) -> None:
        super().stop()
        self.active = False
        self.notify()

    def tick(self, now: int) -> None:
        if not self.active or now < self._due:
            return
        if self.repeat:
            self._due += self.timeout_ms
        else:
            self.active = False
        self.notify()
        self.emit(1, [Variable(CHAR, self.id)])


MODELS = {
    "dial": DialModel,
    "percentDial": PercentDialModel,
    "switch": SwitchModel,
    "button": ButtonModel,
    "led": LedModel,
    "display": DisplayModel,
    "log": LogModel,
    "timer": TimerModel,
    "radio": RadioModel,
}


def app_factory(spec: ComponentSpec, cid: str, cfg: dict) -> AppComponent:
    return MODELS[spec.type_name](spec, cid, cfg)
