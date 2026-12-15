"""Code mode: scanning the program, generated hub proxies, stubs, and running it."""

import os
import textwrap
from pathlib import Path

import pytest

from brixbot_app.code_runtime import CodeRun
from brixbot_app.editor import templates
from brixbot_app.editor.document import Document
from brixbot_app.engine.project import Project
from brixbot_app.engine.specs import HUB_LIMITS
from brixbot_app.modes import code as C
from brixbot_app.modes import is_generated, switch_mode

PROGRAM = '''
from brixbot import Program

class Robot(Program):
    def on_start(self):
        self.started = True
        self.ticks = 0

    def on_app_percentDialA_change(self, value):
        self.hub.motorA.set_percent(value)
        self.hub.motorA.set_direction("F")

    def on_hub_buttonA_press(self):
        self.app.indicatorA.on()

    def on_hub_buttonA_release(self, duration_mS):
        self.app.indicatorA.off()
        self.log("held", duration_mS, "mS, lit:", self.app.indicatorA.get())

    def on_hub_ledA_flash_complete(self):
        pass

    def on_app_switchA_change(self, on):
        if on:
            self.hub.ledA.flash(2, 2, 3)
        raise ValueError("boom")
'''


def code_doc(source: str = PROGRAM):
    doc = Document(Project(templates.new_project()))
    doc.apply("code", lambda d: switch_mode(d, "code"))

    def add(d):
        d["hub"]["components"] += [{"type": "motor", "id": "A"}, {"type": "button", "id": "A"},
                                   {"type": "led", "id": "A"}]
        d["app"]["components"] += [{"type": "percentDial", "id": "A"}, {"type": "indicator", "id": "A"},
                                   {"type": "switch", "id": "A"}]
        d["code"] = {"file": "robot.py"}
    doc.apply("add", add)
    uses = C.scan(source, doc.data)
    doc.apply("scan", lambda d: C.set_scan(d, uses))
    return doc, uses


def started(doc, tmp_path, source: str = PROGRAM):
    path = tmp_path / "robot.py"
    path.write_text(source)
    app = Project(doc.data).build_app()
    sent, logs, errs = [], [], []
    app.sender = lambda proto, data, ack: sent.append(f"{proto}:{data}")
    app.on_error = errs.append
    run = CodeRun(doc.data, app, path, logs.append, errs.append)
    run.load()
    app.start()
    run.start(0)
    return app, run, sent, logs, errs


# ------------------------------------------------------------------ scan
def test_scan_finds_hub_calls_and_written_handlers():
    _, uses = code_doc()
    assert uses.commands == [["motor", "A", "setPercent"], ["motor", "A", "setDirection"], ["led", "A", "flash"]]
    assert uses.events == [["button", "A", "press"], ["button", "A", "release"]]      # not the empty one
    assert uses.problems == []


@pytest.mark.parametrize("line,problem", [
    ("self.hub.motorB.set_percent(1)", "no hub component motorB"),
    ("self.hub.motorA.spin()", "has no command spin"),
    ("self.hub.buttonA.get_pressed()", "returns a value"),
])
def test_scan_problems(line, problem):
    src = f"from brixbot import Program\nclass R(Program):\n    def on_start(self):\n        {line}\n"
    doc, uses = code_doc(src)
    assert any(problem in p and p.startswith("line 4") for p in uses.problems)
    assert any(problem in e for e in Project(doc.data).verify().errors)        # shown as verify errors


def test_scan_syntax_error_and_unknown_handler():
    _, uses = code_doc("class R(:\n")
    assert uses.problems and uses.problems[0].startswith("line 1")
    _, uses = code_doc("class R:\n    def on_hub_buttonZ_press(self):\n        x = 1\n")
    assert "matches no hub component event" in uses.problems[0]


# ------------------------------------------------------------------ proxies
def test_only_what_is_used_is_generated_and_verified():
    doc, _ = code_doc()
    p = Project(doc.data)
    res = p.verify()
    assert res.ok, res.errors
    socks = {s["protocol"]: s for s in doc.data["sockets"]}
    assert [sc[C.MARK] for sc in socks["CODE0"]["schemas"]] == [
        ["motor", "A", "setPercent"], ["motor", "A", "setDirection"], ["led", "A", "flash"]]
    assert [sc[C.MARK] for sc in socks["CODE1"]["schemas"]] == [["button", "A", "press"], ["button", "A", "release"]]
    assert len(doc.data["hub"]["functions"]) == 5 and all(is_generated(f) for f in doc.data["hub"]["functions"])
    assert res.hub_config_len < HUB_LIMITS["config_len"] and "#" not in p.generate()


def test_proxies_follow_the_program():
    doc, _ = code_doc()
    uses = C.scan("from brixbot import Program\nclass R(Program):\n    pass\n", doc.data)
    doc.apply("scan", lambda d: C.set_scan(d, uses))
    assert doc.data["sockets"] == [] and doc.data["hub"]["functions"] == []
    assert not any("events" in c for c in doc.data["hub"]["components"])


# ------------------------------------------------------------------ stub
def test_stub_new_and_then_only_missing_handlers():
    doc, _ = code_doc()
    text = C.stub(doc.data)
    compile(text, "robot.py", "exec")
    assert "def on_hub_buttonA_release(self, duration_mS):" in text
    assert "def on_app_percentDialA_change(self, value):" in text
    assert "#   self.hub.motorA: set_percent(percent), set_direction(direction)" in text
    assert C.stub(doc.data, text) == text                                   # nothing missing
    assert C.scan(text, doc.data).events == []                               # empty handlers cost nothing
    mine = "from brixbot import Program\n\nclass R(Program):\n    def on_hub_buttonA_press(self):\n        x = 1\n# end\n"
    more = C.stub(doc.data, mine)
    assert more.startswith(mine[:mine.index("# end")]) and more.endswith("# end\n")
    assert more.count("def on_hub_buttonA_press") == 1 and "def on_hub_motorA" not in more
    assert "def on_app_switchA_change(self, on):" in more
    compile(more, "robot.py", "exec")


# ------------------------------------------------------------------ run
def test_run_sends_commands_and_calls_handlers(tmp_path):
    doc, _ = code_doc()
    app, run, sent, logs, errs = started(doc, tmp_path)
    assert run.program.started
    app.resolve("percentDial", "A").user_change(55)
    assert sent == ["CODE0:A055", "CODE0:BF"]
    assert app.handle_frame("CODE1", "A")                                    # hub: button A pressed
    assert app.resolve("indicator", "A").lit
    assert app.handle_frame("CODE1", "B00350")                               # released after 350 mS
    assert not app.resolve("indicator", "A").lit
    assert logs == ["held 350 mS, lit: False"] and errs == []


def test_handler_error_is_reported_with_its_line(tmp_path):
    doc, _ = code_doc()
    app, run, sent, logs, errs = started(doc, tmp_path)
    app.resolve("switch", "A").user_set(True)
    assert sent == ["CODE0:C002002003"]                                        # flash(2, 2, 3) went out first
    line = PROGRAM.splitlines().index('        raise ValueError("boom")') + 1
    assert errs == [f"robot.py on_app_switchA_change (line {line}): ValueError: boom"]
    app.resolve("percentDial", "A").user_change(1)                         # still running
    assert sent[-1] == "CODE0:BF"


def test_bad_calls_raise_code_errors(tmp_path):
    src = textwrap.dedent('''
        from brixbot import Program
        class R(Program):
            def on_app_percentDialA_change(self, value):
                self.hub.motorA.set_percent(value, 2)
            def on_app_switchA_change(self, on):
                getattr(self.hub.ledA, "on")()
    ''')
    doc, _ = code_doc(src)
    app, run, sent, logs, errs = started(doc, tmp_path, src)
    app.resolve("percentDial", "A").user_change(5)
    app.resolve("switch", "A").user_set(True)
    assert "takes 1 value(s), got 2" in errs[0]
    assert "is not in the hub config" in errs[1] and sent == []


def test_timers(tmp_path):
    src = textwrap.dedent('''
        from brixbot import Program
        class R(Program):
            def on_start(self):
                self.seen = []
                self.tid = self.every(100, lambda: self.seen.append("every"))
                self.after(250, self.later)
            def later(self):
                self.seen.append("after")
                self.cancel(self.tid)
    ''')
    doc, _ = code_doc(src)
    app, run, *_ = started(doc, tmp_path, src)
    for now in (50, 100, 200, 250, 300, 400):
        run.tick(now)
    assert run.program.seen == ["every", "every", "after"]
    run.stop()
    assert run._timers == {} and app.event_hook is None


def test_load_needs_a_program_class(tmp_path):
    doc, _ = code_doc()
    (tmp_path / "robot.py").write_text("x = 1\n")
    run = CodeRun(doc.data, Project(doc.data).build_app(), tmp_path / "robot.py", print, print)
    with pytest.raises(Exception, match="no class deriving from brixbot.Program"):
        run.load()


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


def test_code_mode_in_the_window(win, tmp_path):
    w, app = win
    w.action_new()
    assert not w.code.box.isVisibleTo(w)
    w.set_mode("code")
    assert w.code.box.isVisibleTo(w) and w.col_areas["link"].isVisibleTo(w)
    w.project.save(tmp_path / "bot.json")
    w.add_component("hub", "led")
    w.add_component("app", "switch")
    w.add_component("app", "indicator")
    w.code.generate()
    prog = tmp_path / "bot.py"
    assert prog.exists() and w.doc.data["code"]["file"] == "bot.py" and w.code.dock.isVisibleTo(w)
    # write a handler (as an outside IDE would), then the watcher's rescan
    text = prog.read_text().replace(
        "    def on_app_switchA_change(self, on):\n        pass",
        "    def on_app_switchA_change(self, on):\n"
        "        self.app.indicatorA.set(on)\n        if on:\n            self.hub.ledA.on()")
    prog.write_text(text)
    w.code._outside_change()
    assert w.doc.data["code"]["uses"]["commands"] == [["led", "A", "on"]]
    assert [s["protocol"] for s in w.doc.data["sockets"]] == ["CODE0"]
    assert w.verify_result.ok, w.verify_result.errors
    assert w.code.editor.toPlainText() == text                              # the editor follows the file
    w.action_run()                                                          # app side only (no hub)
    assert w.running and w.code.run is not None
    w.app_program.resolve("switch", "A").user_set(True)
    app.processEvents()
    assert w.app_program.resolve("indicator", "A").lit
    w.action_stop()
    assert w.code.run is None and w.app_program.event_hook is None
