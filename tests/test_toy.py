"""Toy mode: links from app controls to hub leds / motors, compiled into an ordinary project."""

import json
import os

import pytest

from brixbot_app.editor import templates
from brixbot_app.editor.document import Document
from brixbot_app.engine.project import Project
from brixbot_app.engine.specs import HUB_LIMITS
from brixbot_app.modes import GENERATED_KEY, can_switch, is_generated, mode_of, switch_mode
from brixbot_app.modes.toy import PROTOCOL, link_of, links, set_link, targets


def toy_doc(links_: bool = True) -> Document:
    doc = Document(Project(templates.new_project()))
    doc.apply("toy", lambda d: switch_mode(d, "toy"))

    def add(d):
        d["hub"]["components"] += [{"type": "led", "id": "A"}, {"type": "led", "id": "B"},
                                   {"type": "motor", "id": "A"}]
        d["app"]["components"] += [{"type": "switch", "id": "A"}, {"type": "button", "id": "B"},
                                   {"type": "percentDial", "id": "C"}]
    doc.apply("add", add)
    if links_:
        doc.apply("link", lambda d: (set_link(d, ("switch", "A"), ("led", "A")),
                                     set_link(d, ("button", "B"), ("led", "A")),
                                     set_link(d, ("percentDial", "C"), ("motor", "A"))))
    return doc


def run_app(doc):
    prog = Project(doc.data).build_app()
    sent, errors = [], []
    prog.sender = lambda proto, data, ack: sent.append(f"{proto}:{data}")
    prog.on_error = errors.append
    prog.start()
    return prog, sent, errors


def test_links_compile_to_a_verified_project():
    doc = toy_doc()
    p = Project(doc.data)
    res = p.verify()
    assert res.ok, res.errors
    assert res.hub_config_len < HUB_LIMITS["config_len"]
    d = doc.data
    assert [s["protocol"] for s in d["sockets"]] == [PROTOCOL]
    # hub functions per target (led A shared by two controls; led B is not linked)
    assert [f["#name"] for f in d["hub"]["functions"]] == ["led A on", "led A off", "motor A percent"]
    assert all(is_generated(f) for f in d["hub"]["functions"] + d["app"]["functions"])
    assert GENERATED_KEY not in p.generate() and "#" not in p.generate()


def test_app_controls_send_the_right_messages():
    prog, sent, errors = run_app(toy_doc())
    prog.resolve("switch", "A").user_set(True)
    prog.resolve("switch", "A").user_set(False)
    prog.resolve("button", "B").user_press()
    prog.resolve("button", "B").user_release()
    prog.resolve("percentDial", "C").user_change(40)
    prog.resolve("percentDial", "C").user_change(0)
    assert not errors
    assert sent == ["TOY00:A", "TOY00:B", "TOY00:A", "TOY00:B", "TOY00:C040", "TOY00:C000"]


def test_hub_runs_led_and_motor_commands():
    hub = Project(toy_doc().data).build_hub()
    d = toy_doc().data
    motor_fn = next(f for f in d["hub"]["functions"] if f["#name"] == "motor A percent")
    groups = motor_fn["conditionBlock"]["conditionGroups"]
    # 0 % -> idle; else setPercent then setDirection forward (applies the percent)
    assert [op["commandId"] for op in groups[0]["onTrue"]] == [3]
    assert [op["commandId"] for op in groups[1]["onTrue"]] == [1, 3]
    assert groups[1]["onTrue"][1]["inArgs"][0]["fixedVal"]["value"] == "F"
    assert hub.sockets[PROTOCOL] is not None


def test_editing_keeps_generated_items_in_step():
    doc = toy_doc()
    n_fns = len(doc.data["app"]["functions"])
    doc.apply("rename", lambda d: d["app"]["components"][0].__setitem__("#name", "big switch"))
    assert len(doc.data["app"]["functions"]) == n_fns                  # regenerated, not added
    assert doc.data["app"]["functions"][0]["#name"] == "big switch -> led A"
    # removing the dial drops its link and everything made for it
    doc.apply("delete dial", lambda d: d["app"]["components"].pop(2))
    assert link_of(doc.data, {"type": "percentDial", "id": "C"}) is None
    assert [f["#name"] for f in doc.data["hub"]["functions"]] == ["led A on", "led A off"]
    assert Project(doc.data).verify().ok
    doc.undo()
    assert len(links(doc.data)) == 3


def test_unlinked_and_unlink():
    doc = toy_doc(links_=False)
    res = Project(doc.data).verify()
    assert any("drives nothing yet" in e for e in res.errors)
    assert not doc.data["sockets"] and not doc.data["hub"]["functions"]
    sw = doc.data["app"]["components"][0]
    assert [t["id"] for t in targets(doc.data, sw)] == ["A", "B"]                # the leds
    assert [t["type"] for t in targets(doc.data, doc.data["app"]["components"][2])] == ["motor"]
    doc.apply("link", lambda d: set_link(d, ("switch", "A"), ("led", "B")))
    assert link_of(doc.data, sw) == ("led", "B")
    doc.apply("unlink", lambda d: set_link(d, ("switch", "A"), None))
    assert link_of(doc.data, sw) is None and not doc.data["sockets"]
    # a stale or mismatched link is dropped on the next change
    doc.apply("bad", lambda d: d["toy"]["links"].append({"app": ["switch", "A"], "hub": ["motor", "A"]}))
    assert links(doc.data) == []


def test_other_types_are_reported_and_builder_takes_over():
    doc = toy_doc()
    doc.apply("add log", lambda d: d["app"]["components"].append({"type": "log", "id": "L"}))
    assert any("no app log" in e for e in Project(doc.data).verify().errors)
    doc.apply("del log", lambda d: d["app"]["components"].pop())
    assert can_switch(doc.data, "builder") and not can_switch(doc.data, "toy")
    doc.apply("builder", lambda d: switch_mode(d, "builder"))
    assert mode_of(doc.data).name == "builder"
    assert not any(is_generated(f) for f in doc.data["hub"]["functions"])        # now ordinary items
    prog, sent, _ = run_app(doc)
    prog.resolve("switch", "A").user_set(True)
    assert sent == ["TOY00:A"]                                                    # still works


def test_save_and_reopen(tmp_path):
    doc = toy_doc()
    Project(doc.data).save(tmp_path / "toy.json")
    raw = json.loads((tmp_path / "toy.json").read_text())
    assert raw["mode"] == "toy" and len(raw["toy"]["links"]) == 3
    again = Document(Project.load(tmp_path / "toy.json"))
    assert again.data == doc.data and not again.dirty


# ------------------------------------------------------------------ GUI
@pytest.fixture
def win(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QSettings
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from brixbot_app.gui import theme
    from brixbot_app.gui.main_window import MainWindow
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(theme, "_settings", lambda: QSettings(ini, QSettings.Format.IniFormat))
    w = MainWindow()
    w.ask = lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Ok
    w.show()
    yield w, app
    w.doc.observers.clear()
    w.close()


def flush(app):
    """Run pending events, including the deferred deletes of rebuilt cards' widgets."""
    from PySide6.QtCore import QCoreApplication, QEvent
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_toy_in_the_window(win):
    from PySide6.QtWidgets import QComboBox
    w, app = win
    w.action_new()
    w.set_mode("toy")
    assert w.project.mode == "toy" and not w.col_areas["link"].isVisibleTo(w)
    app_menu = w.col_app.add_menu.actions()[0].menu()
    assert [a.text() for a in app_menu.actions()] == ["percentDial", "switch", "button"]
    w.add_component("hub", "led")
    w.add_component("app", "switch")
    flush(app)
    combo = w.col_app.findChild(QComboBox, "toyLink")
    assert [combo.itemText(i) for i in range(combo.count())] == ["(nothing)", "led A (D5)"]
    combo.setCurrentIndex(1)
    for _ in range(3):
        app.processEvents()
    assert link_of(w.doc.data, w.doc.data["app"]["components"][0]) == ("led", "A")
    assert w.verify_result.ok, w.verify_result.errors
    w.action_run()
    w.app_program.resolve("switch", "A").user_set(True)
    app.processEvents()
    w.action_stop()
    w.action_undo()                                     # undo the link
    assert links(w.doc.data) == []


def test_card_combo_shows_the_current_link(win):
    from PySide6.QtWidgets import QComboBox
    w, app = win
    w.action_new()
    w.set_mode("toy")
    w.add_component("hub", "led")
    w.add_component("hub", "led")
    w.add_component("app", "switch")
    w.doc.apply("link", lambda d: set_link(d, ("switch", "A"), ("led", "B")))
    flush(app)
    combo = w.col_app.findChild(QComboBox, "toyLink")
    assert combo.currentText() == "led B (D4)"
