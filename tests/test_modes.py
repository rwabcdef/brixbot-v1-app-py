"""Editing modes: the framework (modes/), with a test-only mode that generates one item."""

import json
import os

import pytest

from brixbot_app import modes
from brixbot_app.editor import templates
from brixbot_app.editor.document import Document
from brixbot_app.engine.project import Project
from brixbot_app.modes import GENERATED_KEY, Mode, can_switch, is_generated, mode_of, switch_mode

DEMO = os.path.join(os.path.dirname(__file__), "..", "examples", "demo_project.json")


class EchoMode(Mode):
    """Generates an app display for every app switch (stands in for Toy / Code)."""
    name = "echo"
    title = "Echo"
    panes = ("hub", "app")
    app_types = ("switch",)
    hub_types = ("led",)
    functions = False

    def sync(self, data):
        modes.remove_generated(data)
        comps = data["app"].setdefault("components", [])
        for c in [c for c in comps if c.get("type") == "switch"]:
            comps.append({"type": "display", "id": c["id"], GENERATED_KEY: self.name})

    def issues(self, data):
        return [] if data.get("echo", {}).get("ok", True) else ["echo: not ok"]


@pytest.fixture
def echo(monkeypatch):
    monkeypatch.setitem(modes.MODES, "echo", EchoMode())
    return modes.MODES["echo"]


def new_doc():
    return Document(Project(templates.new_project()))


def test_builder_is_the_default_and_is_saved_first(tmp_path):
    p = Project.load(DEMO)
    assert p.mode == "builder" and mode_of(p.data).name == "builder"
    doc = Document(p)
    doc.apply("rename", lambda d: d["hub"]["components"][0].__setitem__("#name", "x"))
    p.save(tmp_path / "x.json")
    saved = json.loads((tmp_path / "x.json").read_text())
    assert list(saved)[:6] == ["#comment", "mode", "hardware", "hub", "sockets", "app"]   # file comments first
    assert saved["mode"] == "builder"


def test_an_older_file_is_migrated_and_saved_in_key_order(tmp_path):
    old = {"hub": {}, "app": {}, "hardware": "brixbot-uno-r4-v1", "sockets": [], "zzz": 1,
           "code": {"file": "robot.py", "problems": ["line 1: x"]}, "mode": "code"}
    (tmp_path / "old.json").write_text(json.dumps(old))
    p = Project.load(tmp_path / "old.json")
    assert p.data["codeFile"] == "robot.py" and p.data["code"] == {"problems": ["line 1: x"]}
    p.save()
    assert list(json.loads((tmp_path / "old.json").read_text())) == [
        "mode", "codeFile", "hardware", "hub", "sockets", "app", "zzz", "code"]
    (tmp_path / "builder.json").write_text(json.dumps({"hub": {}, "code": {"file": "a.py"}}))
    p = Project.load(tmp_path / "builder.json")
    assert p.data["mode"] == "builder" and p.data["codeFile"] == "a.py" and "code" not in p.data


def test_unknown_mode_falls_back_to_builder():
    assert mode_of({"mode": "nonesuch"}).name == "builder"


def test_sync_runs_in_the_same_undo_step(echo):
    doc = new_doc()
    doc.apply("mode", lambda d: switch_mode(d, "echo"))
    doc.apply("add switch", lambda d: d["app"]["components"].append({"type": "switch", "id": "A"}))
    comps = doc.data["app"]["components"]
    assert [(c["type"], is_generated(c)) for c in comps] == [("switch", False), ("display", True)]
    doc.undo()                                          # switch and its display go together
    assert doc.data["app"]["components"] == []
    doc.redo()
    assert len(doc.data["app"]["components"]) == 2


def test_generated_items_are_regenerated_not_duplicated(echo):
    doc = new_doc()
    doc.apply("mode", lambda d: switch_mode(d, "echo"))
    doc.apply("add", lambda d: d["app"]["components"].append({"type": "switch", "id": "A"}))
    doc.apply("rename", lambda d: d["app"]["components"][0].__setitem__("#name", "s"))
    assert sum(is_generated(c) for c in doc.data["app"]["components"]) == 1
    p = Project(doc.data)
    assert p.verify().ok
    assert GENERATED_KEY not in p.generate()            # a comment key: never sent to the hub


def test_switching(echo):
    d = templates.new_project()
    assert can_switch(d, "echo") and not can_switch(d, "builder")       # already builder
    switch_mode(d, "echo")
    d["app"]["components"].append({"type": "switch", "id": "A"})
    echo.sync(d)
    assert not can_switch(d, "echo")                    # already echo
    assert can_switch(d, "builder")                     # always back to Builder
    switch_mode(d, "builder")
    assert d["mode"] == "builder" and not any(is_generated(c) for c in d["app"]["components"])
    assert len(d["app"]["components"]) == 2             # the generated display is kept, now ordinary
    assert not can_switch(d, "echo")                    # not from a project with content (v1)


def test_mode_issues_are_verify_errors(echo):
    d = templates.new_project()
    switch_mode(d, "echo")
    d["echo"] = {"ok": False}
    assert "echo: not ok" in Project(d).verify().errors


# ------------------------------------------------------------------ GUI
@pytest.fixture
def win(echo, tmp_path, monkeypatch):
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


def _menu_texts(menu):
    return [a.text() for a in menu.actions() if a.isVisible()]


def test_window_follows_the_mode(win):
    w, app = win
    w.action_new()
    assert all(a.isVisibleTo(w) for a in w.col_areas.values())
    assert "Function" in _menu_texts(w.col_app.add_menu)
    w.set_mode("echo")
    app.processEvents()
    assert w.project.mode == "echo" and w.mode_actions["echo"].isChecked()
    assert not w.col_areas["link"].isVisibleTo(w) and w.col_areas["hub"].isVisibleTo(w)
    assert _menu_texts(w.col_app.add_menu) == ["Component"]             # no functions or globals
    comp_menu = w.col_app.add_menu.actions()[0].menu()
    assert [a.text() for a in comp_menu.actions()] == ["switch"]

    w.add_component("app", "switch")
    gen = ("app", "components", 1)
    assert is_generated(w.doc.get(gen))
    w.select(gen)
    assert w.panel._read_only                           # generated: shown, not editable
    w.delete_item(gen)
    assert is_generated(w.doc.get(gen))                 # not deleted

    w.set_mode("builder")                               # ask() answers Ok
    app.processEvents()
    assert w.project.mode == "builder" and w.col_areas["link"].isVisibleTo(w)
    assert not is_generated(w.doc.get(gen))
    w.select(gen)
    assert not w.panel._read_only
