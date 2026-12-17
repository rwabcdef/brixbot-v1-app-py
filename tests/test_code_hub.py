"""Code mode hub handlers: Python functions compiled to hub functions (modes/code_hub.py)."""

import ast
import textwrap

import pytest

from brixbot_app import code_api as A
from brixbot_app.modes import code as C
from brixbot_app.modes.code_hub import HubCodeError, compile_handler

HEAD = '''\
from brixbot import *
LIMIT = 50
hub = Hub()
ledsSocket = LedSocket()
motorsSocket = MotorSocket()
buttonsSocket = ButtonSocket()
ledA = Led('A', socket=ledsSocket)
motorA = Motor('A', socket=motorsSocket)
buttonB = HubButton('B', socket=buttonsSocket)
buttonC = HubButton('C')
switchA = Switch('A')
'''
ID = [("id", "char")]
PERCENT = [("id", "char"), ("percent", "uint8")]


def compiled(tmp_path, body: str, params=ID, name: str = "h"):
    src = HEAD + textwrap.dedent(body)
    path = tmp_path / "robot.py"
    path.write_text(src)
    old = A.set_context(None)
    try:
        module = C.exec_program(path, A.Context())
    finally:
        A.set_context(old)
    return compile_handler(ast.parse(src), vars(module)[name], params), src


def line_of(src: str, text: str) -> int:
    return next(i for i, ln in enumerate(src.splitlines(), 1) if text in ln)


def test_straight_statements_make_a_basic_function(tmp_path):
    done, _ = compiled(tmp_path, '''
        def h(id, percent):
            """docstring"""
            motorA.setPercent(percent)
            motorA.setDirection('F')
            pass
    ''', PERCENT)
    fn = done.function
    assert fn["type"] == "basic" and fn["#name"] == "h"
    assert fn["args"] == [{"#name": "id", "type": "char"}, {"#name": "percent", "type": "uint8"}]
    assert fn["operationBlock"] == [
        {"type": "command", "componentType": "motor", "componentId": "A", "commandId": 1, "inArgs": [{"argIndex": 1}]},
        {"type": "command", "componentType": "motor", "componentId": "A", "commandId": 3,
         "inArgs": [{"fixedVal": "F"}]}]
    assert [(c.id, cmd, cond) for c, cmd, cond in done.commands] == [("A", "setPercent", ""), ("A", "setDirection", "")]


def test_if_elif_else_makes_condition_groups(tmp_path):
    done, _ = compiled(tmp_path, '''
        def h(id, percent):
            if percent == 0:
                motorA.setDirection('I')
            elif percent > LIMIT and id == 'A':
                motorA.setPercent(LIMIT)
            elif 10 >= percent or percent != -1:
                pass
            else:
                motorA.setPercent(percent)
    ''', PERCENT)
    groups = done.function["conditionBlock"]["conditionGroups"]
    assert done.function["type"] == "conditional"
    assert [g["type"] for g in groups] == ["if", "elif", "elif", "else"]
    assert groups[0]["conditions"] == [{"leftVar": {"argIndex": 1}, "rightFixedVal": 0, "operator": "equal"}]
    assert groups[1]["conditions"] == [
        {"leftVar": {"argIndex": 1}, "rightFixedVal": 50, "operator": "greaterthan"},      # a module constant
        {"leftVar": {"argIndex": 0}, "rightFixedVal": "A", "operator": "equal"}]
    assert groups[1]["connectors"] == ["and"]
    assert groups[1]["onTrue"][0]["inArgs"] == [{"fixedVal": 50}]
    assert groups[2]["conditions"][0] == {"leftFixedVal": 10, "rightVar": {"argIndex": 1},
                                          "operator": "greaterthanorequal"}
    assert groups[2]["conditions"][1]["rightFixedVal"] == -1 and groups[2]["connectors"] == ["or"]
    assert groups[2]["onTrue"] == [] and "conditions" not in groups[3]
    assert [cond for _, _, cond in done.commands] == ["percent == 0", "percent > LIMIT and id == 'A'", "else"]


def test_socket_write_sends_a_hub_to_app_schema(tmp_path):
    done, _ = compiled(tmp_path, '''
        def h(id, duration_mS):
            buttonsSocket.write("release", False, id, duration_mS)
            buttonsSocket.write(buttonsSocket.schema("press"), False, 'B')
    ''', [("id", "char"), ("duration_mS", "uint16")])
    assert done.function["operationBlock"] == [
        {"type": "message", "protocol": "BUTN0", "schema": 1, "args": [{"argIndex": 0}, {"argIndex": 1}]},
        {"type": "message", "protocol": "BUTN0", "schema": 0, "args": [{"fixedVal": "B"}]}]


def test_send_event_sends_its_schema_with_the_components_id(tmp_path):
    done, _ = compiled(tmp_path, '''
        def h(id, duration_mS):
            buttonB.sendRelease(duration_mS)
            buttonB.sendPress()
    ''', [("id", "char"), ("duration_mS", "uint16")])
    assert done.function["operationBlock"] == [
        {"type": "message", "protocol": "BUTN0", "schema": 1, "args": [{"fixedVal": "B"}, {"argIndex": 1}]},
        {"type": "message", "protocol": "BUTN0", "schema": 0, "args": [{"fixedVal": "B"}]}]


@pytest.mark.parametrize("body,line,message", [
    ("    if id.strip() == 'A':\n        ledA.on()", "id.strip()", ".strip() can't run on the hub"),
    ("    x = 1", "x = 1", "can't run an assignment"),
    ("    for i in id:\n        ledA.on()", "for i", "can't run a loop"),
    ("    if id == 'A':\n        if id == 'B':\n            ledA.on()", "id == 'B'", "can't nest an if"),
    ("    ledA.on()\n    if id == 'A':\n        ledA.off()", "if id == 'A'", "only statement"),
    ("    if id == 'A' and id == 'B' or id == 'C':\n        ledA.on()", "and id", "only and, or only or"),
    ("    if id:\n        ledA.on()", "if id:", "compares two values"),
    ("    if 'A' == 'A':\n        ledA.on()", "'A' == 'A'", "needs a parameter"),
    ("    ledA.getState()", "getState", "returns a value"),
    ("    ledA.flash(1)", "flash", "takes 3 value(s), got 1"),
    ("    ledA.blink()", "blink", "has no command 'blink'"),
    ("    switchA.set(True)", "switchA.set", "is an app component"),
    ("    log('x')", "log", "can't run log()"),
    ("    ledsSocket.write('on', False, id)", "write", "the hub sends HUB_TO_APP schemas"),
    ("    buttonsSocket.write('press', False)", "write", "takes 1 value(s) (id), got 0"),
    ("    buttonsSocket.write('blink', False, id)", "write", "has no schema 'blink'"),
    ("    ledA.flash(id, hub, 1)", "flash", "hub is not a value the hub can use"),
    ("    ledA.flash(id, nowhere, 1)", "flash", "nowhere is not defined"),
    ("    buttonC.sendPress()", "sendPress", "buttonC.sendPress(): no schema"),
    ("    buttonB.sendRelease()", "sendRelease", "takes 1 value(s) (duration_mS), got 0"),
    ("    buttonB.sendBlink()", "sendBlink", "has no command 'sendBlink' (it sends: sendPress, sendRelease, sendLongPress)"),
])
def test_what_the_hub_cannot_run_is_an_error_with_its_line(tmp_path, body, line, message):
    with pytest.raises(HubCodeError) as err:
        _, src = compiled(tmp_path, "def h(id):\n" + body + "\n")
    src = HEAD + "def h(id):\n" + body + "\n"
    assert err.value.line == line_of(src, line)
    assert message in str(err.value) and str(err.value).startswith("h: ")


def test_the_parameters_must_match_what_the_hub_passes(tmp_path):
    with pytest.raises(HubCodeError, match=r"takes 1 parameter\(s\), but the hub passes 2 \(id, percent\)"):
        compiled(tmp_path, "def h(id):\n    pass\n", PERCENT)
    with pytest.raises(HubCodeError, match="plain parameters only"):
        compiled(tmp_path, "def h(*values):\n    pass\n")


def test_a_lambda_cannot_be_a_hub_handler(tmp_path):
    with pytest.raises(HubCodeError, match="must be a def"):
        compiled(tmp_path, "h = lambda id: ledA.on()\n")
