"""Per-mode additions to the column cards (the GUI side of modes/).

decorate(mode, window, card, side, comp) adds what a mode shows on a
component card; CARD_HOOKS maps mode names to their hook. A new mode with
something to show on cards adds a hook here; Builder has none.

Changes go through window.doc.apply(), so the mode's sync() regenerates its
items in the same undo step.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QWidget

from ..modes import Mode
from ..modes import toy
from .cards import Card


def _toy_card(window, card: Card, side: str, comp: dict) -> None:
    data = window.doc.data
    key = (str(comp.get("type")), str(comp.get("id")))
    name = comp.get("#name") or f"{comp.get('type')} {comp.get('id')}"
    if side == "hub":
        drivers = [c.get("#name") or f"{c.get('type')} {c.get('id')}"
                   for c in (data.get("app") or {}).get("components") or []
                   if isinstance(c, dict) and toy.link_of(data, c) == key]
        card.add_row("driven by " + ", ".join(drivers) if drivers else "not driven by any app control")
        return
    if comp.get("type") not in toy.LINKABLE:
        return
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(QLabel("drives"))
    combo = QComboBox()
    combo.setObjectName("toyLink")
    combo.addItem("(nothing)", "")
    for t in toy.targets(data, comp):                   # item data "type|id" (Qt can't match tuples)
        combo.addItem(t.get("#name") or f"{t.get('type')} {t.get('id')}", f"{t.get('type')}|{t.get('id')}")
    current = toy.link_of(data, comp)
    combo.setCurrentIndex(max(0, combo.findData("|".join(current) if current else "")))
    combo.setEnabled(not window.running)
    if combo.count() == 1:
        combo.setToolTip(f"add a hub {' or '.join(toy.LINKABLE[comp['type']])} first")

    def picked(_i: int) -> None:
        target = tuple(combo.currentData().split("|", 1)) if combo.currentData() else None
        label = f"{name} drives {combo.currentText()}" if target else f"{name} drives nothing"

        def apply() -> None:            # after this signal: the change rebuilds the cards (and this combo)
            if window._can_edit():
                window.doc.apply(label, lambda d: toy.set_link(d, key, target))
                window.log(label)
        QTimer.singleShot(0, apply)

    combo.currentIndexChanged.connect(picked)
    lay.addWidget(combo, 1)
    card.add_widget(row)


def _code_card(window, card: Card, side: str, comp: dict) -> None:
    """The component's name in code, and (hub) what the program uses of it."""
    from ..modes import code as C
    name = C.comp_name(comp)
    card.add_row(f"self.{side}.{name}")
    if side != "hub":
        return
    uses = C.description(window.doc.data).get("uses") or {}
    key = [str(comp.get("type")), str(comp.get("id"))]
    calls = [C.snake(u[2]) for u in uses.get("commands") or [] if u[:2] == key]
    handles = [C.snake(u[2]) for u in uses.get("events") or [] if u[:2] == key]
    if calls:
        card.add_row("code calls " + ", ".join(calls))
    if handles:
        card.add_row("code handles " + ", ".join(handles))


CARD_HOOKS: dict[str, Callable] = {"toy": _toy_card, "code": _code_card}


def decorate(mode: Mode, window, card: Card, side: str, comp: dict) -> None:
    hook = CARD_HOOKS.get(mode.name)
    if hook is not None:
        hook(window, card, side, comp)
