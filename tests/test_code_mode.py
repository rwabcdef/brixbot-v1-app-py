"""Code mode: a Python program declares the project; declared items, stubs, and running it."""

import os
from pathlib import Path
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

# Common
hub = Hub()
app = App()

ledSocket = LedSocket("LEDS0", rollCode=345)
motorSocket = MotorSocket("MOTR0")
buttonSocket = ButtonSocket("BUTN0")

ledGreen = Led(ID_LED_GREEN, hwSlot=0, socket=ledSocket)
motorA = Motor('A', socket=motorSocket)
buttonA = HubButton('A', socket=buttonSocket)
hub.addComponent(ledGreen)
hub.addComponent(motorA)
hub.addComponent(buttonA)

# App
switchA = Switch(ID_SWITCH_A)
dialA = PercentDial('A')
lampA = Indicator('A')

done = []

def pressed(id):
    done.append(id)
    lampA.on()
    log("pressed", id, lampA.get())

buttonSocket.addHandler("press", pressed)

def switchA_onChange(id, on):
    if on:
        ledGreen.on()           # app: sends LEDS0 on
    raise ValueError("boom")

def dialA_onChange(id, value):
    motorA.setPercent(value)

def onStart():
    log("started")

switchA.setOnChange(switchA_onChange)
dialA.setOnChange(dialA_onChange)
app.setOnStart(onStart)
app.addComponent(switchA)
app.addComponent(dialA)
app.addComponent(lampA)

# Hub
def ledGreen_onOn(id):
    if id == ID_LED_GREEN:
        ledGreen.on()

ledSocket.addHandler("on", ledGreen_onOn)

def motorA_onSetPercent(id, percent):
    if percent == 0:
        motorA.setDirection('I')
    else:
        motorA.setPercent(percent)
        motorA.setDirection('F')

motorSocket.addHandler("setPercent", motorA_onSetPercent)

def buttonA_onPress(id):
    buttonA.sendPress()
    ledGreen.off()

buttonA.setOnPress(buttonA_onPress)
'''


def code_doc(tmp_path, source: str = PROGRAM):
    path = tmp_path / "robot.py"
    path.write_text(source)
    doc = Document(Project(templates.new_project()))
    doc.apply("code", lambda d: switch_mode(d, "code"))
    declared = C.declare(path, doc.data)
    doc.apply("declare", lambda d: (C.set_declared(d, declared), C.set_code_file(d, "robot.py")))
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
    assert [s["protocol"] for s in d["sockets"]] == ["LEDS0", "MOTR0", "BUTN0"]
    assert all(is_generated(x) for x in d["hub"]["components"] + d["hub"]["functions"] + d["sockets"])
    fns = {f["#name"]: f for f in d["hub"]["functions"]}
    on = fns["ledGreen_onOn"]
    assert on["type"] == "conditional"
    assert on["conditionBlock"]["conditionGroups"] == [{
        "type": "if", "conditions": [{"leftVar": {"argIndex": 0}, "rightFixedVal": "G", "operator": "equal"}],
        "onTrue": [{"type": "command", "componentType": "led", "componentId": "G", "commandId": 1}]}]
    assert d["sockets"][0]["schemas"][0]["functions"] == [{"functionId": on["id"], "args": [{"commonArgsIndex": 0}]}]
    motor = fns["motorA_onSetPercent"]["conditionBlock"]["conditionGroups"]
    assert [g["type"] for g in motor] == ["if", "else"] and len(motor[1]["onTrue"]) == 2
    assert d["sockets"][1]["schemas"][0]["functions"][0]["args"] == [{"commonArgsIndex": 0}, {"argsIndex": 0}]
    press = fns["buttonA_onPress"]
    assert press["operationBlock"][0] == {"type": "message", "protocol": "BUTN0", "schema": 0,
                                          "args": [{"fixedVal": "A"}]}
    led = d["hub"]["components"][0]
    assert led["hwSlot"] == 0 and led["#code"]["name"] == "ledGreen"
    assert led["#code"]["uses"] == ["on ← LEDS0 on if id == ID_LED_GREEN", "off ← buttonA press"]
    assert d["hub"]["components"][1]["#code"]["uses"] == [
        "setDirection ← MOTR0 setPercent if percent == 0", "setPercent ← MOTR0 setPercent",
        "setDirection ← MOTR0 setPercent"]
    assert d["hub"]["components"][2]["events"] == [
        {"eventId": 1, "functions": [{"functionId": press["id"], "args": [{"outArgIndex": 0}]}]}]
    assert d["app"]["components"][0]["#code"]["uses"] == ["change → switchA_onChange"]
    assert "#" not in p.generate()


def test_a_plain_socket_with_its_own_schemas_works_like_a_predefined_one(tmp_path):
    schemas = """ledSchemas = [
    Socket.Schema("on", Socket.Schema.Direction.APP_TO_HUB, [VariableType("id", VariableType.Type.CHAR)],
                  [VariableType("cmd", VariableType.Type.CHAR, "1")]),
    Socket.Schema("off", Socket.Schema.Direction.APP_TO_HUB, [VariableType("id", VariableType.Type.CHAR)],
                  [VariableType("cmd", VariableType.Type.CHAR, "0")]),
    Socket.Schema("flash", Socket.Schema.Direction.APP_TO_HUB, [VariableType("id", VariableType.Type.CHAR)],
                  [VariableType("cmd", VariableType.Type.CHAR, "F")],
                  [VariableType("onPeriods", VariableType.Type.UINT8),
                   VariableType("offPeriods", VariableType.Type.UINT8),
                   VariableType("numFlashes", VariableType.Type.UINT8)]),
    Socket.Schema("flashComplete", Socket.Schema.Direction.HUB_TO_APP, [VariableType("id", VariableType.Type.CHAR)],
                  [VariableType("cmd", VariableType.Type.CHAR, "C")]),
]
ledSocket = Socket("LEDS0", schemas=ledSchemas, rollCode=345)"""
    plain = PROGRAM.replace('ledSocket = LedSocket("LEDS0", rollCode=345)', schemas)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    doc_a, declared_a, path_a = code_doc(tmp_path / "a")
    doc_b, declared_b, path_b = code_doc(tmp_path / "b", plain)
    assert declared_b.problems == []
    assert Project(doc_a.data).generate() == Project(doc_b.data).generate()
    frames = []
    for doc, path in ((doc_a, path_a), (doc_b, path_b)):
        app, run, sent, logs, errs = started(doc, path)
        app.resolve("switch", "A").user_set(True)
        frames.append(sent)
        run.stop()
    assert frames == [["LEDS0:G1"], ["LEDS0:G1"]]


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
    ("ledGreen.setSchema('blink', ledSocket.schema('on'))", "has no command or event 'blink'"),
    ("buttonA.setSchema('press', ledSocket.schema('on'))", "setSchema('press') (an event) needs a HUB_TO_APP"),
    ("ledSocket.addHandler('blink', print)", "LEDS0 has no schema 'blink' (schemas: on, off, flash, flashComplete)"),
    ("Socket('TOO_LONG')", "five chars"),
    ("Socket('XXXX0', schemas=ledSocket)", "schemas= takes a list"),
    ("ledSocket.addSchema(motorSocket.schema('setPercent'))", "already in socket MOTR0"),
    ("Socket('XXXX0', schemas=[Socket.Schema('a', Socket.Schema.Direction.APP_TO_HUB, "
     "[VariableType('id', VariableType.Type.CHAR)]), Socket.Schema('b', Socket.Schema.Direction.APP_TO_HUB, "
     "[VariableType('who', VariableType.Type.CHAR)])])", "other common args"),
    ("Led('G', socket=ledSchemas)", "NameError"),
])
def test_declare_errors_have_their_line(tmp_path, bad, problem):
    src = PROGRAM.replace("done = []", bad + "\ndone = []")
    doc, declared, _ = code_doc(tmp_path, src)
    line = src.splitlines().index(bad.splitlines()[-1]) + 1
    assert declared.failed and declared.problems[0].startswith(f"line {line}: ")
    assert problem in declared.problems[0]
    assert any(problem in e for e in Project(doc.data).verify().errors)       # shown as a verify error


def test_a_hub_handler_the_hub_cannot_run_is_a_problem_with_its_line(tmp_path):
    src = PROGRAM.replace("    if id == ID_LED_GREEN:", "    if id.strip() == ID_LED_GREEN:")
    doc, declared, _ = code_doc(tmp_path, src)
    line = src.splitlines().index("    if id.strip() == ID_LED_GREEN:") + 1
    assert not declared.failed and len(declared.problems) == 1
    assert declared.problems[0].startswith(f"line {line}: LEDS0 on: ledGreen_onOn: .strip() can't run on the hub")
    assert not Project(doc.data).verify().ok


def test_components_must_be_added(tmp_path):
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
    doc.apply("code", lambda d: (switch_mode(d, "code"), C.set_code_file(d, "robot.py")))
    return doc


def test_stub_declares_the_components_on_screen(tmp_path):
    doc = screen_doc()
    text = C.stub(doc.data)
    assert "ledsSocket = LedSocket('LEDS0')" in text and "buttonsSocket = ButtonSocket('BUTN0')" in text
    assert ("# LedSocket: one message per schema (payload: the fields in order)\n"
            "#   on             app -> hub  id '1'                                  turn the led on\n") in text
    assert "#   flashComplete  hub -> app  id 'C'                                  a flash finished\n" in text
    assert C.socket_comment("led") + "\nledsSocket = LedSocket('LEDS0')" in text
    assert "def ledA_onFlashComplete():\n    ledA.sendFlashComplete()" in text
    assert "def ledsSocket_onFlashComplete(id):\n    pass" in text
    assert "#   release    hub -> app  id 'R' duration_mS  it was released, after duration_mS\n" in text
    assert "ledA = Led('A', hwSlot=1, socket=ledsSocket)\nhub.addComponent(ledA)" in text
    assert "buttonA = HubButton('A', socket=buttonsSocket, releaseActive=True)" in text and "appButtonA = AppButton('A')" in text
    assert "def ledA_onOn(id):\n    if id == 'A':\n        ledA.on()\n\n\nledsSocket.addHandler('on', ledA_onOn)" in text
    assert "def buttonA_onRelease(id, duration_mS):\n    buttonA.sendRelease(duration_mS)" in text
    assert "buttonsSocket.addHandler('press', buttonsSocket_onPress)" in text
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


def test_the_socket_classes_carry_the_comment_generate_code_writes():
    source = Path(A.__file__).read_text(encoding="utf-8")
    for ctype, cls in A.PREDEFINED_SOCKETS.items():
        assert f"{C.socket_comment(ctype)}\nclass {cls.__name__}(Socket):" in source, cls.__name__


def test_stub_writes_sections_and_adds_into_them(tmp_path):
    doc = screen_doc()
    text = C.stub(doc.data)
    banners = [text.index(f"{C.DIVIDER}\n# region {t}\n{C.DIVIDER}\n") for t in ("Common", "App", "Hub")]
    assert banners == sorted(banners)
    common, app, hub = text[banners[0]:banners[1]], text[banners[1]:banners[2]], text[banners[2]:]
    assert "hub = Hub()\napp = App()" in common and "LedSocket(" in common and "ledA = Led(" in common
    assert "switchA_onChange" in app and "buttonsSocket_onPress" in app and "Led(" not in app
    assert "def ledA_onOn(id):" in hub and "buttonA.setOnPress(buttonA_onPress)" in hub and "Switch(" not in hub
    path = tmp_path / "robot.py"
    path.write_text(text)
    hub_at = lambda t: t.index(C.DIVIDER + "\n# region Hub")
    app_at = lambda t: t.index(C.DIVIDER + "\n# region App")
    added = C.add_declaration(text, C.declare(path, doc.data), "app", "switch", doc.data)
    assert app_at(added) < added.index("switchB = Switch('B')") < hub_at(added)
    added = C.add_declaration(added, C.declare(path, doc.data), "hub", "led", doc.data)
    assert added.index("ledB = Led('B', socket=ledsSocket)") < app_at(added)        # Common, the socket it has
    assert added.count("LedSocket(") == 1 and hub_at(added) < added.index("def ledB_onOn(id):")
    added = C.add_declaration(added, C.declare(path, doc.data), "hub", "timer", doc.data)
    assert added.index("timerA = HubTimer('A', socket=timersSocket)") < app_at(added)  # Common, a TimerSocket
    assert added.count("timersSocket = TimerSocket('TIMR0')") == 1 and C.socket_comment("timer") in added
    assert app_at(added) < added.index("def timersSocket_onTimeout(id):") < hub_at(added)
    assert hub_at(added) < added.index("def timerA_onTimeout(id):\n    timerA.sendTimeout()")
    assert "timerA.setOnTimeout(timerA_onTimeout)" in added
    assert "def timerA_onSetTimeout(id, timeout_mS):\n    if id == 'A':\n        timerA.setTimeout(timeout_mS)" in added
    assert "timersSocket.addHandler('start', timerA_onStart)" in added
    assert "timersSocket.addHandler('stop', timerA_onStop)" in added
    added = C.add_socket_declaration(added, C.declare(path, doc.data), doc.data)
    assert app_at(added) > added.index('sockASocket = Socket("SOCKA", schemas=sockASchemas)')
    assert added.rstrip().endswith("<function>))\n\n" + C.ENDREGION)
    assert added.count(C.ENDREGION) == 3
    path.write_text(added)
    declared = C.declare(path, doc.data)
    assert declared.problems == []
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert Project(doc.data).verify().ok, Project(doc.data).verify().errors


def two_of_each_doc():
    doc = Document(Project(templates.new_project()))
    doc.apply("add", lambda d: d["hub"]["components"].extend(
        {"type": t, "id": i} for t in ("led", "button") for i in "AB"))
    doc.apply("code", lambda d: (switch_mode(d, "code"), C.set_code_file(d, "robot.py")))
    return doc


def test_stub_shares_one_handler_per_schema(tmp_path):
    counts = {}
    for shared in (True, False):
        doc = two_of_each_doc()
        text = C.stub(doc.data, shared=shared)
        path = tmp_path / f"robot_{shared}.py"
        path.write_text(text)
        declared = C.declare(path, doc.data)
        assert declared.problems == []
        doc.apply("declare", lambda d: C.set_declared(d, declared))
        assert Project(doc.data).verify().ok, Project(doc.data).verify().errors
        counts[shared] = len(declared.hub_functions)
        if shared:
            assert ("def leds_onOn(id):\n    if id == 'A':\n        ledA.on()\n    elif id == 'B':\n"
                    "        ledB.on()\n\n\nledsSocket.addHandler('on', leds_onOn)") in text
            assert ("def buttons_onRelease(id, duration_mS):\n    if id == 'A':\n"
                    "        buttonA.sendRelease(duration_mS)\n    elif id == 'B':\n"
                    "        buttonB.sendRelease(duration_mS)\n\n\n"
                    "buttonA.setOnRelease(buttons_onRelease)\nbuttonB.setOnRelease(buttons_onRelease)") in text
            assert "def ledB_onFlashComplete():" in text         # no id in the event: one per led
            assert "def ledA_onOn(" not in text
            hub = doc.data["hub"]["components"]
            fids = {c["id"]: c["events"][1]["functions"][0]["functionId"] for c in hub if c["type"] == "button"}
            assert fids["A"] == fids["B"]                          # one function, bound to both
        else:
            assert "def ledA_onOn(id):" in text and "leds_onOn" not in text
    # leds: on, off, flash shared + 2 flashComplete; buttons: 3 shared
    assert counts == {True: 3 + 2 + 3, False: 2 * 4 + 2 * 3}


def test_shared_event_handlers_by_socket_write(tmp_path):
    sizes = {}
    for write in (False, True):
        doc = two_of_each_doc()
        text = C.stub(doc.data, shared=True, write_events=write)
        path = tmp_path / f"robot_{write}.py"
        path.write_text(text)
        declared = C.declare(path, doc.data)
        assert declared.problems == []
        doc.apply("declare", lambda d: C.set_declared(d, declared))
        assert Project(doc.data).verify().ok, Project(doc.data).verify().errors
        sizes[write] = len(Project(doc.data).generate())
        if write:
            assert ("def buttons_onRelease(id, duration_mS):\n"
                    "    buttonsSocket.write('release', False, id, duration_mS)\n\n\n"
                    "buttonA.setOnRelease(buttons_onRelease)\nbuttonB.setOnRelease(buttons_onRelease)") in text
            assert "def ledA_onFlashComplete():\n    ledA.sendFlashComplete()" in text   # no id: as before
            assert "def leds_onOn(id):\n    if id == 'A':" in text                       # commands: as before
            assert len(declared.hub_functions) == 8
    assert sizes[True] < sizes[False]


def test_stub_adds_only_what_is_missing(tmp_path):
    doc = screen_doc()
    mine = "from brixbot import *\n\nh = Hub()\nledA = Led('A')\nh.addComponent(ledA)\n# end\n"
    path = tmp_path / "robot.py"
    path.write_text(mine)
    more = C.stub(doc.data, mine, C.declare(path, doc.data))
    assert more.startswith(mine) and more.count("Led(") == 1
    assert "h.addComponent(buttonA)" in more and "app = App()" in more and "ButtonSocket(" in more
    path.write_text(more)
    assert C.declare(path, doc.data).problems == []
    added = C.add_declaration(more, C.declare(path, doc.data), "hub", "led", doc.data)
    assert "ledB = Led('B', socket=ledsSocket)" in added and "ledsSocket = LedSocket('LEDS0')" in added


def test_socket_skeleton_declares_as_it_is(tmp_path):
    doc, declared, path = code_doc(tmp_path)
    text = C.add_socket_declaration(PROGRAM, declared, doc.data)
    assert 'sockASocket = Socket("SOCKA", schemas=sockASchemas)' in text
    assert "#     if id == 'G':\n#         ledGreen.on()" in text
    path.write_text(text)
    declared = C.declare(path, doc.data)
    assert declared.problems == []
    doc.apply("declare", lambda d: C.set_declared(d, declared))
    assert [s["protocol"] for s in doc.data["sockets"]] == ["LEDS0", "MOTR0", "BUTN0", "SOCKA"]
    assert Project(doc.data).verify().ok
    again = C.add_socket_declaration(text, declared, doc.data)
    assert 'sockBSocket = Socket("SOCKB", schemas=sockBSchemas)' in again


# ------------------------------------------------------------------ run
def test_run_sends_schemas_and_calls_callbacks(tmp_path):
    doc, _, path = code_doc(tmp_path)
    app, run, sent, logs, errs = started(doc, path)
    assert logs == ["started"]
    app.resolve("percentDial", "A").user_change(55)
    assert sent == ["MOTR0:AP055"]                                         # id A, setPercent, 55
    assert app.handle_frame("BUTN0", "AP")                                  # hub: button A pressed
    assert app.resolve("indicator", "A").lit
    assert logs[-1] == "pressed A True" and errs == []


def test_callback_error_is_reported_with_its_line(tmp_path):
    doc, _, path = code_doc(tmp_path)
    app, run, sent, logs, errs = started(doc, path)
    app.resolve("switch", "A").user_set(True)
    assert sent == ["LEDS0:G1"]                                             # ledGreen.on() went out first
    line = PROGRAM.splitlines().index('    raise ValueError("boom")') + 1
    assert errs == [f"robot.py switchA_onChange (line {line}): ValueError: boom"]
    app.resolve("percentDial", "A").user_change(1)                         # still running
    assert sent[-1] == "MOTR0:AP001"


def test_bad_calls_raise_code_errors(tmp_path):
    src = PROGRAM.replace("    motorA.setPercent(value)", "    motorA.setPercent(value, 2)") \
                 .replace("ledGreen.on()           # app", "ledGreen.getState()      # app")
    doc, _, path = code_doc(tmp_path, src)
    app, run, sent, logs, errs = started(doc, path)
    app.resolve("percentDial", "A").user_change(5)
    app.resolve("switch", "A").user_set(True)
    assert "too many values" in errs[0]
    assert "no schema" in errs[1] and sent == []


def test_send_event_in_an_app_callback_is_reported(tmp_path):
    src = PROGRAM.replace("    motorA.setPercent(value)", "    buttonA.sendPress()")
    doc, _, path = code_doc(tmp_path, src)
    app, run, sent, logs, errs = started(doc, path)
    app.resolve("percentDial", "A").user_change(5)
    assert "<HubButton A>.sendPress() runs in a hub handler" in errs[0] and sent == []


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
    path.write_text(PROGRAM.replace('motorSocket = MotorSocket("MOTR0")', 'motorSocket = MotorSocket("MOTR1")'))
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
    assert prog.exists() and w.doc.data["codeFile"] == "bot.py" and w.code.dock.isVisibleTo(w)
    assert all(is_generated(c) for c in w.doc.data["hub"]["components"] + w.doc.data["app"]["components"])
    w.add_component("app", "indicator")             # Code mode: appended to the file
    assert "indicatorA = Indicator('A')" in prog.read_text()
    assert [c["type"] for c in w.doc.data["app"]["components"]] == ["switch", "indicator"]
    w.add_socket()                                  # Code mode: a skeleton appended to the file
    assert 'sockASocket = Socket("SOCKA", schemas=sockASchemas)' in prog.read_text()
    assert [s["protocol"] for s in w.doc.data["sockets"]] == ["LEDS0", "SOCKA"]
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


def test_a_program_calling_exit_is_reported(tmp_path):
    path = tmp_path / "robot.py"
    path.write_text("import sys\nsys.exit()\n")
    declared = C.declare(path, two_of_each_doc().data)
    assert declared.failed and "SystemExit" in declared.problems[0]


def test_shared_handlers_tick_box(win, tmp_path):
    w, app = win
    w.action_new()
    w.project.save(tmp_path / "bot.json")
    w.add_component("hub", "led")
    w.add_component("hub", "led")
    w.set_mode("code")
    assert w.code.chk_shared.isChecked()                   # default on
    w.code.chk_shared.setChecked(False)
    w.code.generate()
    text = (tmp_path / "bot.py").read_text()
    assert "def ledA_onOn(id):" in text and "def ledB_onOn(id):" in text and "leds_onOn" not in text
    from brixbot_app.gui import code_panel, theme
    assert theme._settings().value(code_panel.SHARED_KEY, True, type=bool) is False   # remembered
    (tmp_path / "bot.py").write_text("nope()\n")    # does not run: Generate writes it anew
    w.code.chk_shared.setChecked(True)
    w.code.generate()
    assert "def leds_onOn(id):" in (tmp_path / "bot.py").read_text()
    assert w.verify_result.ok, w.verify_result.errors
    assert not w.code.chk_write.isChecked() and w.code.chk_write.isEnabled()   # default off
    w.code.chk_shared.setChecked(False)
    assert not w.code.chk_write.isEnabled()                                     # only for shared handlers
    w.code.chk_shared.setChecked(True)
    w.code.chk_write.setChecked(True)
    assert w.code._style() == {"shared": True, "write_events": True}
    assert theme._settings().value(code_panel.WRITE_KEY, False, type=bool) is True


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
    assert "ledA = Led('A', hwSlot=0, socket=ledsSocket)" in text and "Program" not in text.split('"""')[2]
    assert w.verify_result.ok, w.verify_result.errors
    assert is_generated(w.doc.data["hub"]["components"][0])
