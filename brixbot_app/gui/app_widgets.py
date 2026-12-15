"""Qt views of the app component models (engine/app_components.py).

A view forwards user input to its model (user_* methods) and redraws when
the model notifies. Views are only enabled while the app is running.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QDial, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout,
    QWidget,
)

from ..engine import app_components as M


class _View(QWidget):
    def __init__(self, model: M.AppComponent):
        super().__init__()
        self.model = model
        model.add_observer(self.refresh)

    def refresh(self) -> None:
        pass


class DialView(_View):
    def __init__(self, model: M.DialModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.dial = QDial()
        self.dial.setRange(model.min, model.max)
        self.dial.setNotchesVisible(True)
        self.dial.setFixedSize(90, 90)
        self.value = QLabel()
        self.value.setStyleSheet("font-size: 20px; font-weight: 600;")
        lay.addWidget(self.dial)
        lay.addWidget(self.value, 1, Qt.AlignmentFlag.AlignCenter)
        # coalesce fast dial movement: send the latest value at most every 80 ms
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(80)
        self._pending.timeout.connect(lambda: model.user_change(self.dial.value()))
        self.dial.valueChanged.connect(self._moved)
        self.refresh()

    def _moved(self, v: int) -> None:
        self.value.setText(self.text(v))
        if not self._pending.isActive():
            self._pending.start()

    def text(self, v: int) -> str:
        return str(v)

    def refresh(self) -> None:
        self.dial.blockSignals(True)
        self.dial.setValue(self.model.value)
        self.dial.blockSignals(False)
        self.value.setText(self.text(self.model.value))


class PercentDialView(DialView):
    """The dial at 0 - 100 %, notched every 10 %."""

    def __init__(self, model: M.PercentDialModel):
        super().__init__(model)
        self.dial.setNotchTarget(10)
        self.dial.setPageStep(10)

    def text(self, v: int) -> str:
        return f"{v}%"


class SwitchView(_View):
    def __init__(self, model: M.SwitchModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.btn = QPushButton()
        self.btn.setCheckable(True)
        self.btn.toggled.connect(model.user_set)
        lay.addWidget(self.btn)
        self.refresh()

    def refresh(self) -> None:
        self.btn.blockSignals(True)
        self.btn.setChecked(self.model.on)
        self.btn.blockSignals(False)
        self.btn.setText(self.model.on_text if self.model.on else self.model.off_text)


class RadioView(_View):
    """One radio button per model button; up to 4 in a row, more in a column."""

    def __init__(self, model: M.RadioModel):
        super().__init__(model)
        lay = QHBoxLayout(self) if len(model.buttons) <= 4 else QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.radios: dict[str, QRadioButton] = {}
        for value, text in model.buttons:
            rb = QRadioButton(text)
            rb.setToolTip(f"value {value!r}")
            rb.toggled.connect(lambda on, v=value: on and model.user_select(v))
            self.group.addButton(rb)
            self.radios[value] = rb
            lay.addWidget(rb)
        lay.addStretch(1)
        self.refresh()

    def refresh(self) -> None:
        rb = self.radios.get(self.model.value)
        if rb is not None and not rb.isChecked():
            rb.blockSignals(True)
            rb.setChecked(True)
            rb.blockSignals(False)


class ButtonView(_View):
    def __init__(self, model: M.ButtonModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.btn = QPushButton(model.text)
        self.btn.pressed.connect(model.user_press)
        self.btn.released.connect(model.user_release)
        lay.addWidget(self.btn)


class IndicatorView(_View):
    def __init__(self, model: M.IndicatorModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.lamp = QLabel()
        self.lamp.setObjectName("lamp")
        self.lamp.setFixedSize(22, 22)
        self.state = QLabel()
        lay.addWidget(self.lamp)
        lay.addWidget(self.state, 1)
        self.refresh()

    def refresh(self) -> None:
        # unlit: the theme's lamp colour (QLabel#lamp); lit: the model's colour on top
        self.lamp.setStyleSheet(f"background: {self.model.color};" if self.model.lit else "")
        self.state.setText("on" if self.model.lit else "off")


class DisplayView(_View):
    def __init__(self, model: M.DisplayModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.text = QLabel()
        self.text.setStyleSheet("font-size: 18px; font-family: Consolas, monospace;")
        lay.addWidget(self.text)
        self.refresh()

    def refresh(self) -> None:
        m = self.model
        self.text.setText(f"{m.prefix}{m.text}{m.suffix}" if m.text else "-")


class LogView(_View):
    def __init__(self, model: M.LogModel):
        super().__init__(model)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.box = QPlainTextEdit()
        self.box.setReadOnly(True)
        self.box.setMinimumHeight(120)
        self.box.setMaximumBlockCount(M.LogModel.MAX_LINES)
        lay.addWidget(self.box)
        self._shown = 0

    def refresh(self) -> None:
        lines = self.model.lines
        if len(lines) < self._shown or not lines:
            self.box.clear()
            self._shown = 0
        for line in lines[self._shown:]:
            self.box.appendPlainText(line)
        self._shown = len(lines)


class TimerView(_View):
    def __init__(self, model: M.TimerModel):
        super().__init__(model)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.text = QLabel()
        lay.addWidget(self.text)
        self.refresh()

    def refresh(self) -> None:
        m = self.model
        self.text.setText(f"{'running' if m.active else 'stopped'}  ({m.timeout_ms} mS{', repeat' if m.repeat else ''})")


VIEWS = {
    "dial": DialView,
    "percentDial": PercentDialView,
    "switch": SwitchView,
    "button": ButtonView,
    "indicator": IndicatorView,
    "display": DisplayView,
    "log": LogView,
    "timer": TimerView,
    "radio": RadioView,
}


def make_view(model: M.AppComponent) -> QWidget:
    return VIEWS[model.type_name](model)
