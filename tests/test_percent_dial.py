"""The app's percent dial: a dial fixed at 0 - 100 %, for a motor's duty cycle."""

import os

import pytest

from brixbot_app.editor import controls, templates
from brixbot_app.engine import errors as E
from brixbot_app.engine.app_components import PercentDialModel
from brixbot_app.engine.project import Project
from brixbot_app.engine.runtime import Command
from brixbot_app.engine.specs import APP_SPECS
from brixbot_app.engine.variable import NONE, UINT8, Variable

SPEC = APP_SPECS["percentDial"]


def _cmd(model, cid, *args):
    c = Command()
    c.component, c.command_id, c.in_args = model, cid, list(args)
    c.ret_arg = Variable(NONE)
    return c.execute(), c.ret_arg.value


def test_spec_is_the_dial_with_only_a_start_value():
    dial = APP_SPECS["dial"]
    assert SPEC.commands == dial.commands and SPEC.events == dial.events
    assert SPEC.init_args == ("value",)


def test_range_is_fixed_at_0_to_100():
    d = PercentDialModel(SPEC, "A", {})
    assert (d.min, d.max, d.value) == (0, 100, 0)
    d = PercentDialModel(SPEC, "A", {"args": [{"key": "min", "value": 20}, {"key": "max", "value": 40},
                                              {"key": "value", "value": 150}]})
    assert (d.min, d.max, d.value) == (0, 100, 100)          # min / max ignored, value clamped
    with pytest.raises(E.BuildError):
        PercentDialModel(SPEC, "A", {"args": [{"key": "value", "value": "half"}]})


def test_change_event_and_commands():
    d = PercentDialModel(SPEC, "A", {"args": [{"key": "value", "value": 25}]})
    events = []
    d.event_sink = lambda c, e, o: events.append((e, [v.value for v in o]))
    d.start()
    d.user_change(130)
    assert d.value == 100 and events == [(1, ["A", 100])]
    assert _cmd(d, 1, Variable(UINT8, 60))[0] == E.OK
    assert d.value == 60 and len(events) == 1                 # commands never raise events
    assert _cmd(d, 2) == (E.OK, 60)


def test_new_percent_dial_drives_a_handler_in_a_project():
    data = templates.new_project()
    comps = data["app"]["components"]
    comps.append(templates.new_component("app", "percentDial", comps))
    assert comps[0]["type"] == "percentDial" and comps[0]["id"] == "A"
    fid, _ = controls.new_event_handler(data, "app", 0, SPEC.event(1))
    fn = next(f for f in data["app"]["functions"] if f["id"] == fid)
    assert [a["type"] for a in fn["args"]] == ["char", "uint8"]
    res = Project(data).verify()
    assert res.ok, res.errors
    assert Project(data).build_app().resolve("percentDial", "A").max == 100


def test_view_shows_percent():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from brixbot_app.gui.app_widgets import make_view
    d = PercentDialModel(SPEC, "A", {"args": [{"key": "value", "value": 40}]})
    v = make_view(d)
    assert (v.dial.minimum(), v.dial.maximum(), v.dial.value()) == (0, 100, 40)
    assert v.value.text() == "40%"
    _cmd(d, 1, Variable(UINT8, 75))
    app.processEvents()
    assert v.dial.value() == 75 and v.value.text() == "75%"
