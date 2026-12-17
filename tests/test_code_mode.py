"""Code mode: a Python program declares the project; declared items, stubs, and running it."""

import os
import textwrap

import pytest

from brixbot_app import code_api as A
from brixbot_app.code_runtime import CodeRun
from brixbot_app.editor import templates
from brixbot_app.editor.document import Document
from brixbot_app.engine.project import Project
from brixbot_app.modes import code as C
from brixbot_app.modes import can_switch, is_generated, switch_mode

PROGRAM = '''\
from brixbot import *

ID_LED_GREEN = 'G'
ID_SWITCH_A = 'A'

hub = Hub()
app = App()

ledSocket = Socket("LEDS0", rollCode=345)

ledGreen = Led(ID_LED_GREEN, hwSlot=0)
motorA = Motor('A')
buttonA = HubButton('A')
switchA = Switch(ID_SWITCH_A)
dialA = PercentDial('A')
lampA = Indicator('A')

ledOnSchema = Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB,
        [VariableType("id", VariableType.Type.CHAR)],
        [VariableType("onCmd", VariableType.Type.CHAR, "1")], None)
ledOnSchema.addHubAction(ledGreen.on, when={"id": ID_LED_GREEN})
ledSocket.addSchema(ledOnSchema)
ledGreen.setSchema("on", ledOnSchema)

ledFlashEndSchema = Socket.Schema("flashEnd", Socket.Schema.Direction.HUB_TO_APP,
        [VariableType("id", VariableType.Type.CHAR)], [VariableType("cmd", VariableType.Type.CHAR, "E")], None)
ledFlashEndSchema.sendOnHubEvent(ledGreen, "flashComplete")
ledSocket.addSchema(ledFlashEndSchema)

motorSocket = Socket("MOTR0")
percentSchema = Socket.Schema("percent", Socket.Schema.Direction.APP_TO_HUB, None,
        [VariableType("cmd", VariableType.Type.CHAR, "P")], [VariableType("percent", VariableType.Type.UINT8)])
percentSchema.addHubAction(motorA.setPercent, "percent")
percentSchema.addHubAction(motorA.setDirection, "F")
motorSocket.addSchema(percentSchema)
motorA.setSchema("setPercent", percentSchema)

buttonA.onHubEvent("press", ledGreen.off)

done = []

def flashEnd(id):
    done.append(id)
    lampA.on()
    log("flash done", id, lampA.get())

ledFlashEndSchema.addHandler(flashEnd)

def switchA_onChange(id, on):
    if on:
        ledGreen.on()
    raise ValueError("boom")

def dialA_onChange(id, value):
    motorA.setPercent(value)

def onStart():
    log("started")

switchA.setOnChange(switchA_onChange)
dialA.setOnChange(dialA_onChange)
app.setOnStart(onStart)

hub.addComponent(ledGreen)
hub.addComponent(motorA)
hub.addComponent(buttonA)
app.addComponent(switchA)
app.addComponent(dialA)
app.addComponent(lampA)
'''


def code_doc(tmp_path, source: str = PROGRAM):
    path = tmp_path / "robot.py"
    path.write_text(source)
    doc = Document(Project(templates.new_project()))
    doc.apply("code", lambda d: switch_mode(d, "code"))
    declared = C.declare(path, doc.data)
    doc.apply("declare", lambda d: (C.set_declared(d, declared), d["code"].__setitem__("file", "robot.py")))
    return doc, declared, path


def started(doc, path):
    app = Project(doc.data).build_app()
    sent, logs, errs = [], [], []
    app.sender = lambda proto, data, ack: sent.append(f"{proto}:{data}")
    app.on_error = errs.append
    run = CodeRun(app, path, logs.append, errs.append)
    run.load()
    app.start()
    run.start(0)
    return app, run, sent, logs, errs


# ------------------------------------------------------------------ declare
def test_declare_makes_a_verified_project(tmp_path):
    doc, declared, _ = code_doc(tmp_path)
    assert declared.problems == []
    d = doc.data
    p = Project(d)
    res = p.verify()
    assert res.ok, res.errors
    assert [(c["type"], c["id"]) for c in d["hub"]["components"]] == [("led", "G"), ("motor", "A"), ("button", "A")]
    assert [(c["type"], c["id"]) for c in d["app"]["components"]] == [
        ("switch", "A"), ("percentDial", "A"), ("indicator", "A")]
    assert [s["protocol"] for s in d["sockets"]] == ["LEDS0", "MOTR0"]
    assert all(is_generated(x) for x in d["hub"]["components"] + d["hub"]["functions"] + d["sockets"])
    fns = d["hub"]["functions"]
    on = next(f for f in fns if f["type"] == "conditional")
    cond = on["conditionBlock"]["conditionGroups"][0]
    assert cond["conditions"] == [{"leftVar": {"argIndex": 0}, "operator": "equal", "rightFixedVal": "G"}]
    assert d["sockets"][0]["schemas"][0]["functions"] == [{"functionId": on["id"], "args": [{"commonArgsIndex": 0}]}]
    led = d["hub"]["components"][0]
    assert led["hwSlot"] == 0 and led["#code"]["name"] == "ledGreen"
    assert led["#code"]["uses"] == ["on ← LEDS0 on if id = G", "flashComplete → LEDS0 flashEnd", "off ← buttonA press"]
    assert [e["eventId"] for e in d["hub"]["components"][2]["events"]] == [1]          # button press
    assert d["app"]["components"][0]["#code"]["uses"] == ["change → switchA_onChange"]
    assert len(d["sockets"][1]["schemas"][0]["functions"]) == 2                          # setPercent, setDirection
    assert "#" not in p.generate()


def test_declared_items_replace_the_old_ones_and_ordinary_copies(tmp_path):
    doc, _, path = code_doc(tmp_path, "from brixbot import *\nhub = Hub()\n")
    doc.apply("mine", lambda d: d["hub"]["components"].append({"type": "led", "id": "G"}))
    assert not C.declare(path, doc.data).problems
    path.write_text(PROGRAM)
    declared = C.declare(path, doc.data)
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    leds = [c for c in doc.data["hub"]["components"] if c["type"] == "led"]
    assert len(leds) == 1 and is_generated(leds[0])                                     # the file's led G
    path.write_text("from brixbot import *\nhub = Hub()\n")
    declared = C.declare(path, doc.data)
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert doc.data["hub"]["components"] == [] and doc.data["sockets"] == []


@pytest.mark.parametrize("bad,problem", [
    ("ledGreen.setSchema('blink', ledOnSchema)", "has no command 'blink'"),
    ("ledOnSchema.addHubAction(motorA.setPercent)", "takes 1 value(s), got 0"),
    ("ledFlashEndSchema.addHubAction(ledGreen.on)", "addHubAction needs a APP_TO_HUB schema"),
    ("Socket('TOO_LONG')", "five chars"),
    ("ledSocket.addSchema(percentSchema)", "already in socket MOTR0"),
    ("Led('G')\nhub.addComponent(_)", "NameError"),
])
def test_declare_errors_have_their_line(tmp_path, bad, problem):
    src = PROGRAM.replace("done = []", bad + "\ndone = []")
    doc, declared, _ = code_doc(tmp_path, src)
    line = src.splitlines().index(bad.splitlines()[-1]) + 1
    assert declared.failed and declared.problems[0].startswith(f"line {line}: ")
    assert problem in declared.problems[0]
    assert any(problem in e for e in Project(doc.data).verify().errors)       # shown as a verify error


def test_common_args_must_agree_and_components_must_be_added(tmp_path):
    src = PROGRAM.replace('[VariableType("id", VariableType.Type.CHAR)], [VariableType("cmd", VariableType.Type.CHAR, "E")]',
                          '[VariableType("who", VariableType.Type.CHAR)], [VariableType("cmd", VariableType.Type.CHAR, "E")]')
    _, declared, _ = code_doc(tmp_path, src)
    assert "other common args" in declared.problems[0]
    _, declared, _ = code_doc(tmp_path, PROGRAM.replace("hub.addComponent(motorA)\n", ""))
    assert not declared.failed
    assert "motorA is never added (hub.addComponent)" in declared.problems
    assert any("motorA is not added to the hub" in p for p in declared.problems)


def test_a_file_that_fails_keeps_the_previous_items(tmp_path):
    doc, _, path = code_doc(tmp_path)
    before = doc.data["sockets"]
    path.write_text(PROGRAM + "\ndef (\n")
    declared = C.declare(path, doc.data)
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert doc.data["sockets"] == before and "SyntaxError" in doc.data["code"]["problems"][0]


# ------------------------------------------------------------------ stub
def screen_doc():
    doc = Document(Project(templates.new_project()))

    def add(d):
        d["hub"]["components"] += [{"type": "led", "id": "A", "hwSlot": 1}, {"type": "button", "id": "A"}]
        d["app"]["components"] += [{"type": "switch", "id": "A", "args": [{"key": "onText", "value": "go"}]},
                                   {"type": "button", "id": "A"}]
    doc.apply("add", add)
    assert can_switch(doc.data, "code") and not can_switch(doc.data, "toy")
    doc.apply("code", lambda d: (switch_mode(d, "code"), d.__setitem__("code", {"file": "robot.py"})))
    return doc


def test_stub_declares_the_components_on_screen(tmp_path):
    doc = screen_doc()
    text = C.stub(doc.data)
    assert "ledA = Led('A', hwSlot=1)\nhub.addComponent(ledA)" in text
    assert "buttonA = HubButton('A')" in text and "appButtonA = AppButton('A')" in text
    assert "switchA = Switch('A', onText='go')" in text
    assert "def switchA_onChange(id, on):" in text and "switchA.setOnChange(switchA_onChange)" in text
    assert "def appButtonA_onRelease(id, duration_mS):" in text
    path = tmp_path / "robot.py"
    path.write_text(text)
    declared = C.declare(path, doc.data)
    assert declared.problems == [] and len(declared.keys) == 4
    assert C.stub(doc.data, text, declared) == text                         # all declared: unchanged
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert all(is_generated(c) for c in doc.data["hub"]["components"] + doc.data["app"]["components"])
    assert len(doc.data["hub"]["components"]) == 2                          # the ordinary copies went
    assert Project(doc.data).verify().ok


def test_stub_writes_sections_and_adds_into_them(tmp_path):
    doc = screen_doc()
    text = C.stub(doc.data)
    banners = [text.index(f"{C.DIVIDER}\n# region {t}\n{C.DIVIDER}\n") for t in ("App", "Hub", "Sockets")]
    assert banners == sorted(banners)
    app, hub, sockets = text[banners[0]:banners[1]], text[banners[1]:banners[2]], text[banners[2]:]
    assert "app = App()" in app and "switchA_onChange" in app and "Led(" not in app
    assert "hub = Hub()" in hub and "ledA = Led('A', hwSlot=1)" in hub and "Switch(" not in hub
    assert "Socket(" in sockets
    path = tmp_path / "robot.py"
    path.write_text(text)
    added = C.add_declaration(text, C.declare(path, doc.data), "app", "switch", doc.data)
    assert added.index("switchB = Switch('B')") < added.index(C.DIVIDER + "\n# region Hub")
    added = C.add_declaration(added, C.declare(path, doc.data), "hub", "led", doc.data)
    assert added.index(C.DIVIDER + "\n# region Hub") < added.index("ledB = Led('B')") < added.index(C.DIVIDER + "\n# region Sockets")
    added = C.add_socket_declaration(added, C.declare(path, doc.data), doc.data)
    assert added.rstrip().endswith("sockASocket.addSchema(sockASchema)\n\n" + C.ENDREGION)
    assert added.count(C.ENDREGION) == 3
    path.write_text(added)
    assert C.declare(path, doc.data).problems == []


def test_stub_adds_only_what_is_missing(tmp_path):
    doc = screen_doc()
    mine = "from brixbot import *\n\nh = Hub()\nledA = Led('A')\nh.addComponent(ledA)\n# end\n"
    path = tmp_path / "robot.py"
    path.write_text(mine)
    more = C.stub(doc.data, mine, C.declare(path, doc.data))
    assert more.startswith(mine) and more.count("Led(") == 1
    assert "h.addComponent(buttonA)" in more and "app = App()" in more
    path.write_text(more)
    assert C.declare(path, doc.data).problems == []
    added = C.add_declaration(more, C.declare(path, doc.data), "hub", "led", doc.data)
    assert "ledB = Led('B')" in added


def test_socket_skeleton_declares_as_it_is(tmp_path):
    doc, declared, path = code_doc(tmp_path)
    text = C.add_socket_declaration(PROGRAM, declared, doc.data)
    assert 'sockASocket = Socket("SOCKA")' in text
    assert '# sockASchema.addHubAction(ledGreen.on, when={"id": \'G\'})' in text
    path.write_text(text)
    declared = C.declare(path, doc.data)
    assert declared.problems == []
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert [s["protocol"] for s in doc.data["sockets"]] == ["LEDS0", "MOTR0", "SOCKA"]
    assert Project(doc.data).verify().ok
    again = C.add_socket_declaration(text, declared, doc.data)
    assert 'sockBSocket = Socket("SOCKB")' in again


# ------------------------------------------------------------------ run
def test_run_sends_schemas_and_calls_callbacks(tmp_path):
    doc, _, path = code_doc(tmp_path)
    app, run, sent, logs, errs = started(doc, path)
    assert logs == ["started"]
    app.resolve("percentDial", "A").user_change(55)
    assert sent == ["MOTR0:P055"]
    assert app.handle_frame("LEDS0", "GE")                                  # hub: led G flash complete
    assert app.resolve("indicator", "A").lit
    assert logs[-1] == "flash done G True" and errs == []


def test_callback_error_is_reported_with_its_line(tmp_path):
    doc, _, path = code_doc(tmp_path)
    app, run, sent, logs, errs = started(doc, path)
    app.resolve("switch", "A").user_set(True)
    assert sent == ["LEDS0:G1"]                                             # ledGreen.on() went out first
    line = PROGRAM.splitlines().index('    raise ValueError("boom")') + 1
    assert errs == [f"robot.py switchA_onChange (line {line}): ValueError: boom"]
    app.resolve("percentDial", "A").user_change(1)                         # still running
    assert sent[-1] == "MOTR0:P001"


def test_bad_calls_raise_code_errors(tmp_path):
    src = PROGRAM.replace("    motorA.setPercent(value)", "    motorA.setPercent(value, 2)") \
                 .replace("        ledGreen.on()", "        ledGreen.off()")
    doc, _, path = code_doc(tmp_path, src)
    app, run, sent, logs, errs = started(doc, path)
    app.resolve("percentDial", "A").user_change(5)
    app.resolve("switch", "A").user_set(True)
    assert "too many values" in errs[0]
    assert "no schema" in errs[1] and sent == []


def test_timers_and_stop(tmp_path):
    src = textwrap.dedent('''
        from brixbot import *
        app = App()
        seen = []
        def later():
            seen.append("after")
            cancel(tid[0])
        tid = []
        def onStart():
            tid.append(every(100, lambda: seen.append("every")))
            after(250, later)
        def onStop():
            log("stopped", seen)
        app.setOnStart(onStart)
        app.setOnStop(onStop)
    ''')
    doc, _, path = code_doc(tmp_path, src)
    app, run, sent, logs, errs = started(doc, path)
    for now in (50, 100, 200, 250, 300, 400):
        run.tick(now)
    run.stop()
    assert logs == ["stopped ['every', 'every', 'after']"] and errs == []
    assert run._timers == {} and app.event_hook is None and A._ctx is None


def test_declaring_cannot_send(tmp_path):
    _, declared, _ = code_doc(tmp_path, PROGRAM.replace("done = []", "ledGreen.on()\ndone = []"))
    assert "works only while running" in declared.problems[0]


def test_load_fails_when_the_file_changed(tmp_path):
    doc, _, path = code_doc(tmp_path)
    path.write_text(PROGRAM.replace('motorSocket = Socket("MOTR0")', 'motorSocket = Socket("MOTR1")'))
    run = CodeRun(Project(doc.data).build_app(), path, print, print)
    with pytest.raises(A.CodeError, match="MOTR1 is not in the app's config"):
        run.load()
    assert A._ctx is None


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
    w.project.save(tmp_path / "bot.json")
    w.add_component("hub", "led")                   # on screen before Code mode
    w.add_component("app", "switch")
    w.set_mode("code")
    assert w.code.box.isVisibleTo(w) and w.col_link.add_btn.isVisibleTo(w)
    w.add_socket()                                  # no program yet: nothing added
    assert w.doc.data["sockets"] == []
    assert not is_generated(w.doc.data["hub"]["components"][0])
    w.code.generate()
    prog = tmp_path / "bot.py"
    assert prog.exists() and w.doc.data["code"]["file"] == "bot.py" and w.code.dock.isVisibleTo(w)
    assert all(is_generated(c) for c in w.doc.data["hub"]["components"] + w.doc.data["app"]["components"])
    w.add_component("app", "indicator")             # Code mode: appended to the file
    assert "indicatorA = Indicator('A')" in prog.read_text()
    assert [c["type"] for c in w.doc.data["app"]["components"]] == ["switch", "indicator"]
    w.add_socket()                                  # Code mode: a skeleton appended to the file
    assert 'sockASocket = Socket("SOCKA")' in prog.read_text()
    assert [s["protocol"] for s in w.doc.data["sockets"]] == ["SOCKA"]
    # write a callback (as an outside IDE would), then the watcher's declare
    text = prog.read_text().replace("def switchA_onChange(id, on):\n    pass",
                                    "def switchA_onChange(id, on):\n    indicatorA.set(on)")
    prog.write_text(text)
    w.code._outside_change()
    assert w.verify_result.ok, w.verify_result.errors
    assert w.code.editor.toPlainText() == text                              # the editor follows the file
    w.action_run()                                                          # app side only (no hub)
    assert w.running and w.code.run is not None
    w.app_program.resolve("switch", "A").user_set(True)
    app.processEvents()
    assert w.app_program.resolve("indicator", "A").lit
    w.action_stop()
    assert w.code.run is None and w.app_program.event_hook is None


def test_generate_replaces_a_program_that_does_not_run(win, tmp_path):
    w, app = win
    w.action_new()
    w.project.save(tmp_path / "bot.json")
    w.add_component("hub", "led")
    w.set_mode("code")
    old = "from brixbot import Program\n\nclass Robot(Program):\n    pass\n"     # the first Code mode
    (tmp_path / "bot.py").write_text(old)
    w.code.generate()
    assert (tmp_path / "bot.old.py").read_text() == old
    text = (tmp_path / "bot.py").read_text()
    assert "ledA = Led('A', hwSlot=0)" in text and "Program" not in text.split('"""')[2]
    assert w.verify_result.ok, w.verify_result.errors
    assert is_generated(w.doc.data["hub"]["components"][0])
