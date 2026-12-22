"""Hardware slots (available components, pin order) and controls (socket -> command)."""

import copy
import json

from brixbot_app.editor import controls, templates
from brixbot_app.editor.document import Document
from brixbot_app.engine import errors as E
from brixbot_app.engine.hardware import assign_slots, free_slots, hub_layout, load_hardware, slot_errors
from brixbot_app.engine.project import DEFAULT_HARDWARE, HARDWARE_TYPES, Project
from brixbot_app.engine.specs import HUB_SPECS

HW = load_hardware(DEFAULT_HARDWARE)


def test_hardware_file_matches_specs():
    assert DEFAULT_HARDWARE in HARDWARE_TYPES
    assert set(HW.slots) == set(HUB_SPECS)
    for t, spec in HUB_SPECS.items():
        assert len(HW.slots[t]) == spec.slots, t
    assert [s.pin for s in HW.slots["led"]] == ["D5", "D4"]
    assert [s.pin for s in HW.slots["motor"]] == ["M1"]
    assert [s.pin for s in HW.slots["button"]] == ["D7", "D6", "D8"]


def test_slots_explicit_and_first_free():
    comps = [{"type": "led", "id": "A", "hwSlot": 1}, {"type": "led", "id": "B"}, {"type": "led", "id": "C"},
             {"type": "timer", "id": "A"}]
    got = {i: (s.pin if s else None) for i, s in assign_slots(HW, comps).items() if s is None or s.pin}
    assert got == {0: "D4", 1: "D5", 2: None}
    assert free_slots(HW, comps, "led") == []
    assert [s.pin for s in free_slots(HW, comps, "led", keep=0)] == ["D4"]


def test_layout_keeps_order_and_sets_pins():
    comps = [{"type": "timer", "id": "A"}, {"type": "led", "id": "A", "hwSlot": 1},
             {"type": "button", "id": "A", "hwSlot": 1}]
    out, src = hub_layout(HW, comps)
    assert out == [{"type": "timer", "id": "A"}, {"type": "led", "id": "A", "hwSlot": 1, "pin": "D4"},
                   {"type": "button", "id": "A", "hwSlot": 1, "pin": "D6"}]
    assert src == [0, 1, 2]
    p = Project({"hardware": DEFAULT_HARDWARE, "hub": {"components": comps}, "sockets": [], "app": {}})
    hub = json.loads(p.generate())
    assert "hwSlot" not in p.generate()
    assert [c.get("pin") for c in hub["components"]] == [None, "D4", "D6"]
    assert p.verify().ok


SHIELD = load_hardware("brixbot-uno-r4-shield-v1")


def test_shield_pins_are_shared_between_types():
    assert [s.pin for s in SHIELD.slots["led"]] == ["A3", "A0"]
    assert [s.pin for s in SHIELD.slots["button"]] == ["A3", "A0"]
    comps = [{"type": "led", "id": "A", "hwSlot": 1},             # A0
             {"type": "button", "id": "A"},                       # first free: A3
             {"type": "button", "id": "B", "pin": "A0"}]          # taken by the led
    got = {i: (s.pin if s else None) for i, s in assign_slots(SHIELD, comps).items()}
    assert got == {0: "A0", 1: "A3", 2: None}
    assert free_slots(SHIELD, comps, "led") == []
    assert [s.pin for s in free_slots(SHIELD, comps, "led", keep=0)] == ["A0"]
    assert [i for i, _ in slot_errors(SHIELD, comps)] == [2]


def test_shield_build_checks_pins_like_the_firmware():
    def verify(comps):
        return Project({"hardware": SHIELD.id, "hub": {"components": comps}, "sockets": [], "app": {}}).verify()
    two = [{"type": "button", "id": "A"}, {"type": "led", "id": "A"}]
    assert verify(two).ok                                        # 2 shared pins, any mix
    assert not verify(two + [{"type": "led", "id": "B"}]).ok     # a third has no pin
    res = verify([{"type": "led", "id": "A", "hwSlot": 0}])
    assert res.ok and json.loads(Project({"hardware": SHIELD.id, "hub": {"components": [
        {"type": "led", "id": "A", "hwSlot": 0}]}, "sockets": [], "app": {}}).generate())["components"][0]["pin"] == "A3"


ADAFRUIT = load_hardware("adafruit-motor-shield-v1-uno-r4")


def test_adafruit_shield_matches_hub_table():
    # hub Brix_HwConfig.cpp, BRIX_HWCONFIG__SHIELD 2
    assert ADAFRUIT.id in HARDWARE_TYPES
    pins = ["D2", "D13", "A0", "A1", "A2", "A3", "A4", "A5"]
    assert [s.pin for s in ADAFRUIT.slots["led"]] == pins
    assert [s.pin for s in ADAFRUIT.slots["button"]] == pins
    assert len(ADAFRUIT.slots["timer"]) == 4
    assert [s.pin for s in ADAFRUIT.slots["motor"]] == ["M1", "M2", "M3", "M4"]
    assert set(ADAFRUIT.slots) <= set(HUB_SPECS)


def test_adafruit_shield_build():
    from brixbot_app.engine.builder import build_side
    def err(comps):
        try:
            build_side("hub", {"components": comps}, [], hw=ADAFRUIT)
        except E.BuildError as exc:
            return exc.code
        return None
    # the hardware test config: led D2, led D13, motor M1
    assert err([{"type": "led", "id": "A", "pin": "D2"}, {"type": "led", "id": "B", "pin": "D13"},
                {"type": "motor", "id": "A", "pin": "M1"}]) is None
    assert err([{"type": "motor", "id": c} for c in "ABCD"]) is None
    assert err([{"type": "motor", "id": c} for c in "ABCDE"]) == E.NO_HW_SLOT
    assert err([{"type": "led", "id": "A", "pin": "D7"}]) == E.NO_HW_SLOT          # 74HCT595 /OE
    assert err([{"type": "led", "id": "A", "pin": "D2"}, {"type": "button", "id": "A", "pin": "D2"}]) == E.NO_HW_SLOT


def test_builder_pin_rules():
    from brixbot_app.engine.builder import build_side
    def err(comps, hw=SHIELD):
        try:
            build_side("hub", {"components": comps}, [], hw=hw)
        except E.BuildError as exc:
            return exc.code
        return None
    assert err([{"type": "led", "id": "A", "pin": "A0"}, {"type": "button", "id": "A", "pin": "A3"}]) is None
    assert err([{"type": "button", "id": "A", "pin": "D1"}]) == E.NO_HW_SLOT       # overload line
    assert err([{"type": "led", "id": "A", "pin": "A0"}, {"type": "button", "id": "A", "pin": "A0"}]) == E.NO_HW_SLOT
    assert err([{"type": "led", "id": "A", "pin": "D9"}]) == E.NO_HW_SLOT          # not a spare pin
    assert err([{"type": "led", "id": "A", "pin": "D7"}], HW) == E.NO_HW_SLOT      # breadboard D7 is a button
    assert err([{"type": "led", "id": "A", "pin": 5}]) == E.BAD_VALUE
    assert err([{"type": "led", "id": c} for c in "AB"], HW) is None
    assert err([{"type": "led", "id": c} for c in "ABC"], HW) == E.NO_HW_SLOT


def test_verify_index_points_at_project_component():
    # an unknown event on the led in slot D3: generated index 2, project index 1
    comps = [{"type": "timer", "id": "A"},
             {"type": "led", "id": "A", "hwSlot": 2, "events": [{"eventId": 9, "functions": [{"functionId": "0"}]}]}]
    res = Project({"hardware": DEFAULT_HARDWARE, "hub": {"components": comps}, "sockets": [], "app": {}}).verify()
    assert not res.ok
    side, exc = res.issues[0]
    assert side == "hub" and exc.index == 1


def test_slot_errors():
    comps = [{"type": "led", "id": "A", "hwSlot": 0}, {"type": "led", "id": "B", "hwSlot": 0},
             {"type": "led", "id": "C", "hwSlot": 7}]
    res = Project({"hardware": DEFAULT_HARDWARE, "hub": {"components": comps}, "sockets": [], "app": {}}).verify()
    bad = sorted({exc.index for _, exc in res.issues if exc.code == E.NO_HW_SLOT})
    assert bad == [1, 2]


def test_new_component_takes_slot():
    c = templates.new_component("hub", "led", [], HW.slots["led"][1])
    assert c == {"type": "led", "id": "A", "#name": "led A (D4)", "hwSlot": 1}


def test_connect_and_disconnect_controls():
    data = templates.new_project()
    doc = Document(Project(data))
    doc.insert(("hub", "components"), {"type": "led", "id": "A", "hwSlot": 0})
    orig = copy.deepcopy(doc.data)
    comp = doc.get(("hub", "components", 0))
    spec = HUB_SPECS["led"]
    doc.apply("on", lambda d: controls.connect(d, "hub", comp, spec.command(1)))
    doc.apply("off", lambda d: controls.connect(d, "hub", comp, spec.command(2), socket=0))
    doc.apply("flash", lambda d: controls.connect(d, "hub", comp, spec.command(3), socket=0))
    doc.apply("on again", lambda d: controls.connect(d, "hub", comp, spec.command(1), socket=0, schema=1))
    d = doc.data
    assert [s["protocol"] for s in d["sockets"]] == ["LEDA0"]
    assert [sc["constantArgs"][0]["value"] for sc in d["sockets"][0]["schemas"]] == ["1", "0", "F"]
    assert len(d["hub"]["functions"]) == 3               # "on" reused
    assert Project(d).verify().ok
    hub = json.loads(Project(d).generate())
    flash = hub["sockets"][0]["schemas"][2]
    assert flash["functions"][0] == {"functionId": "2", "args": [{"argsIndex": 0}, {"argsIndex": 1}, {"argsIndex": 2}]}

    on = controls.connections(d, "hub", comp, 1)
    assert [(c.schema, c.payload) for c in on] == [(0, "1"), (1, "0")]
    doc.apply("dis", lambda d: controls.disconnect(d, "hub", on[1]))
    assert len(controls.connections(doc.data, "hub", comp, 1)) == 1
    assert len(doc.data["hub"]["functions"]) == 3        # still used by schema 0
    off = controls.connections(doc.data, "hub", comp, 2)[0]
    doc.apply("dis", lambda d: controls.disconnect(d, "hub", off))
    assert [f["#name"] for f in doc.data["hub"]["functions"]] == ["led A on", "led A flash"]
    assert Project(doc.data).verify().ok
    while doc.can_undo() and doc.data != orig:
        doc.undo()
    assert doc.data == orig


def test_control_commands():
    assert [c.name for c in controls.control_commands(HUB_SPECS["led"])] == ["on", "off", "flash"]
    assert controls.control_commands(HUB_SPECS["button"]) == []
    t = controls.control_commands(HUB_SPECS["timer"])
    assert [c.name for c in t] == ["start", "stop", "setTimeout"]


def test_control_arg_types_follow_the_command():
    from brixbot_app.engine.specs import APP_SPECS
    data = templates.new_project()
    sw = {"type": "switch", "id": "A"}
    data["app"]["components"].append(sw)
    controls.connect(data, "app", sw, APP_SPECS["switch"].command(1))
    assert data["sockets"][0]["schemas"][0]["args"][0]["type"] == "bool"
    assert data["app"]["functions"][0]["args"][0]["type"] == "bool"
    assert Project(data).verify().ok
    tm = {"type": "timer", "id": "A", "hwSlot": 0}
    data["hub"]["components"].append(tm)
    controls.connect(data, "hub", tm, HUB_SPECS["timer"].command(3))
    assert data["sockets"][1]["schemas"][0]["args"][0]["type"] == "uint16"


def test_motor_slots_and_pins():
    from brixbot_app.engine.builder import build_side
    def err(comps, hw):
        try:
            build_side("hub", {"components": comps}, [], hw=hw)
        except E.BuildError as exc:
            return exc.code
        return None
    assert err([{"type": "motor", "id": "A", "pin": "M1"}], HW) is None
    assert err([{"type": "motor", "id": "A"}, {"type": "motor", "id": "B"}], HW) == E.NO_HW_SLOT   # one L293 bridge
    assert err([{"type": "motor", "id": "A", "pin": "M2"}], HW) == E.NO_HW_SLOT
    assert err([{"type": "motor", "id": c} for c in "ABCD"], SHIELD) is None
    assert err([{"type": "motor", "id": "A", "pin": "M3"}, {"type": "motor", "id": "B", "pin": "M3"}], SHIELD) == E.NO_HW_SLOT
    p = Project({"hardware": DEFAULT_HARDWARE, "hub": {"components": [{"type": "motor", "id": "A", "hwSlot": 0}]},
                 "sockets": [], "app": {}})
    assert json.loads(p.generate())["components"] == [{"type": "motor", "id": "A", "pin": "M1"}]
    assert p.verify().ok


def test_motor_controls():
    assert [c.name for c in controls.control_commands(HUB_SPECS["motor"])] == ["setPercent", "setDirection"]
    data = templates.new_project()
    m = {"type": "motor", "id": "A", "hwSlot": 0}
    data["hub"]["components"].append(m)
    controls.connect(data, "hub", m, HUB_SPECS["motor"].command(1))       # setPercent(uint8)
    controls.connect(data, "hub", m, HUB_SPECS["motor"].command(3), socket=0)   # setDirection(char)
    assert [sc["args"][0]["type"] for sc in data["sockets"][0]["schemas"]] == ["uint8", "char"]
    assert Project(data).verify().ok


def test_servo_shares_the_motor_slots():
    # hub Brix_Servo: takes a MOTORS slot via HwConfig::takeMotor, like a motor
    from brixbot_app.engine.builder import build_side
    def err(comps, hw):
        try:
            build_side("hub", {"components": comps}, [], hw=hw)
        except E.BuildError as exc:
            return exc.code
        return None
    for hw in (HW, SHIELD, ADAFRUIT):
        assert [s.pin for s in hw.slots["servo"]] == [s.pin for s in hw.slots["motor"]], hw.id
    assert err([{"type": "servo", "id": "A", "pin": "M3"}], ADAFRUIT) is None
    assert err([{"type": "motor", "id": "A", "pin": "M3"}, {"type": "servo", "id": "A", "pin": "M3"}], ADAFRUIT) == E.NO_HW_SLOT
    assert err([{"type": "motor", "id": c} for c in "ABC"] + [{"type": "servo", "id": "A"}], ADAFRUIT) is None
    assert err([{"type": "motor", "id": c} for c in "ABCD"] + [{"type": "servo", "id": "A"}], ADAFRUIT) == E.NO_HW_SLOT
    assert err([{"type": "motor", "id": "A"}, {"type": "servo", "id": "A"}], HW) == E.NO_HW_SLOT   # one bridge
    p = Project({"hardware": ADAFRUIT.id, "sockets": [], "app": {},
                 "hub": {"components": [{"type": "motor", "id": "A", "hwSlot": 0}, {"type": "servo", "id": "A"}]}})
    assert json.loads(p.generate())["components"] == [{"type": "motor", "id": "A", "pin": "M1"},
                                                      {"type": "servo", "id": "A", "pin": "M2"}]
    assert p.verify().ok


def test_servo_controls():
    assert [c.name for c in controls.control_commands(HUB_SPECS["servo"])] == ["setPosition"]
    data = templates.new_project()
    data["hardware"] = ADAFRUIT.id
    s = {"type": "servo", "id": "A", "hwSlot": 2}
    data["hub"]["components"].append(s)
    controls.connect(data, "hub", s, HUB_SPECS["servo"].command(1))       # setPosition(int8)
    assert data["sockets"][0]["schemas"][0]["args"][0]["type"] == "int8"
    assert Project(data).verify().ok
