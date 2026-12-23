"""The handlers against the real home: the manager with the demo house, on a bus."""
import time
from unittest.mock import MagicMock

import pytest
from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus

import ovos_skill_home as sk

demo = pytest.importorskip("ovos_home_plugin_demo")
from ovos_phal_plugin_home import HomePlugin  # noqa: E402


@pytest.fixture
def house(tmp_path):
    bus = FakeBus()
    brand = demo.DemoBrand({"language": "da"})
    plugin = HomePlugin(bus=bus, config={"data_dir": str(tmp_path)}, brands={"demo": brand})
    end = time.time() + 3
    while plugin.status.get("demo") != "ok" and time.time() < end:
        time.sleep(0.02)
    yield bus, brand, plugin
    plugin.shutdown()


@pytest.fixture
def skill(house, monkeypatch):
    bus, brand, plugin = house
    monkeypatch.setattr(sk.OVOSSkill, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(sk.OVOSSkill, "__del__", lambda self: None, raising=False)
    s = sk.HomeSkill()
    monkeypatch.setattr(sk.HomeSkill, "bus", bus, raising=False)
    monkeypatch.setattr(sk.HomeSkill, "lang", "da-DK", raising=False)
    monkeypatch.setattr(sk.HomeSkill, "dialog_renderer", None, raising=False)
    s.speak_dialog = MagicMock()
    s.speak = MagicMock()
    s.get_response = MagicMock(return_value=None)
    s.heard = {}
    s.brand = brand
    bus.on("ovos.home.event", s.handle_home_event)
    return s


def msg(thing="", site=None, **data):
    ctx = {"session": {"session_id": site or "test", "site_id": site or "unknown", "lang": "da-DK"}}
    return Message("intent", {"thing": thing, "utterance": thing, **data}, ctx)


def said(s):
    return [(c.args[0], c.args[1] if len(c.args) > 1 else None) for c in s.speak_dialog.call_args_list]


def state(s, device):
    return s.brand._device(device).state


def test_turn_on_by_name(skill):
    skill.handle_turn_on(msg("standerlampen"))
    assert state(skill, "floor")["on"] is True
    assert said(skill) == [("on", {"name": "Standerlampe"})]


def test_turn_off_the_light_where_you_stand(skill):
    skill.bus.emit(Message("ovos.home.site.update", {"site_id": "stue-emkay", "room": "home:stue"}))
    skill.handle_turn_off(msg("lyset", site="stue-emkay"))
    assert state(skill, "ceiling")["on"] is False
    assert said(skill) == [("off", {"name": "Stue"})]


def test_two_ceiling_lamps_ask_which(skill):
    skill.get_response.return_value = "den i køkkenet"
    skill.handle_turn_on(msg("loftlampen"))
    assert skill.get_response.call_args.args[0] == "which"
    assert state(skill, "kitchen_ceiling")["on"] is True
    assert said(skill) == [("on", {"name": "Loftlampe"})]


def test_an_answer_that_adds_something_is_remembered(skill):
    skill.get_response.return_value = "køkkenet"
    skill.handle_turn_on(msg("lampen over bordet i"))       # nothing matches: not_found
    skill.speak_dialog.reset_mock()
    skill.bus.emit(Message("ovos.home.device.update", {"id": "demo:kitchen_ceiling", "add_alias": "lampen over bordet"}))
    skill.handle_turn_on(msg("lampen over bordet"))
    assert state(skill, "kitchen_ceiling")["on"] is True


def test_no_answer_to_which_does_nothing(skill):
    skill.handle_turn_on(msg("loftlampen"))
    assert said(skill) == [] and not state(skill, "kitchen_ceiling")["on"]


def test_all_lights_off(skill):
    skill.handle_turn_off(msg("alt lyset"))
    assert not any(d.state.get("on") for d in skill.brand.house.devices if d.kind == "light")
    assert said(skill) == [("all_off", {})]


def test_a_scene(skill):
    skill.handle_turn_on(msg("film"))
    assert state(skill, "strip")["brightness"] == 20
    assert said(skill) == [("scene", {"name": "Film"})]


def test_brightness_and_dim_with_a_number(skill):
    skill.handle_brightness(msg("standerlampen", value="30"))
    assert state(skill, "floor") == {"on": True, "brightness": 30}
    skill.handle_dimmer(msg("standerlampen til 10 procent"))
    assert state(skill, "floor")["brightness"] == 10
    skill.handle_dimmer(msg("standerlampen"))
    assert state(skill, "floor")["on"] is False            # 10 - 25: off


def test_colour(skill):
    skill.handle_color(msg("lyskæden", color="blå"))
    assert state(skill, "strip")["color"] == {"h": 230, "s": 100}
    skill.handle_color(msg("loftlampen i stuen", color="varmt hvid"))
    assert state(skill, "ceiling")["color_temp"] == 2700
    skill.handle_color(msg("lyskæden", color="plaid"))
    assert said(skill)[-1] == ("no_color", {"color": "plaid"})


def test_heat(skill):
    skill.handle_heat_set(msg("stuen", value="22,5"))
    assert state(skill, "radiator")["target_temperature"] == 22.5
    skill.handle_dimmer(msg("varmen i stuen"))
    assert state(skill, "radiator")["target_temperature"] == 21.5


def test_temperature(skill):
    skill.handle_temperature(msg("stuen"))
    assert said(skill) == [("temperature", {"name": "Stue", "value": 20.9})]   # radiator and air sensor


def test_blinds(skill):
    skill.handle_close(msg("rullegardinet"))
    assert state(skill, "blind")["position"] == 0


def test_status_and_which_are_on(skill):
    skill.handle_status(msg("hoveddøren"))
    skill.handle_status(msg("loftlampen i stuen"))
    skill.handle_which_on(msg())
    assert said(skill)[0] == ("is_closed", {"name": "Hoveddør"})
    assert said(skill)[1] == ("is_on_at", {"name": "Loftlampe", "value": 70})
    assert said(skill)[2][0] == "lights_on"


def test_unknown_goes_to_assist_when_linked(skill):
    skill.bus.on("ovos.assist.process", lambda m: skill.bus.emit(
        m.response({"speech": "Fjernsynet er tændt", "response_type": "action_done"})))
    skill.handle_turn_on(msg("fjernsynet"))
    skill.speak.assert_called_once_with("Fjernsynet er tændt")


def test_unknown_without_assist(skill):
    skill.handle_turn_on(msg("fjernsynet"))
    assert said(skill) == [("not_found", {"thing": "fjernsynet"})]


def test_no_home(monkeypatch):
    monkeypatch.setattr(sk.OVOSSkill, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(sk.OVOSSkill, "__del__", lambda self: None, raising=False)
    s = sk.HomeSkill()
    monkeypatch.setattr(sk.HomeSkill, "bus", FakeBus(), raising=False)
    monkeypatch.setattr(sk, "TIMEOUT", 0.1)
    s.speak_dialog = MagicMock()
    s.speak = MagicMock()
    s.handle_turn_on(msg("lampen"))
    assert s.speak_dialog.call_args.args[0] == "no_home"


def test_alarms_are_said_where_people_talked_last(skill):
    spoken = []
    skill.bus.on("speak", lambda m: spoken.append(m))
    heard = Message("recognizer_loop:utterance", {"utterances": ["hej"]},
                    {"session": {"session_id": "s1", "site_id": "kids"}, "source": "kids-emkay", "destination": "skills"})
    skill._remember_device(heard)
    skill.brand.simulate("leak.detected", "leak")
    assert said(skill) == [] and len(spoken) == 1
    assert spoken[0].context["destination"] == "kids-emkay"


def test_quiet_devices_skip_the_rest(skill):
    spoken = []
    skill.bus.on("speak", lambda m: spoken.append(m))
    skill.bus.emit(Message("ovos.home.announce.update", {"rules": {"contact.opened": True}}))
    skill.bus.emit(Message("ovos.home.site.update", {"site_id": "kids", "announce": False}))
    skill._remember_device(Message("x", {}, {"session": {"session_id": "s1", "site_id": "kids"}, "source": "kids-emkay"}))
    skill.brand.simulate("contact.opened", "door")
    assert spoken == []


#: what peers answers for the device the home is borrowed from
PEER = {"code": "peer_unavailable"}


@pytest.fixture
def borrowed(monkeypatch):
    """The home borrowed from another device through ovos-PHAL-plugin-peers,
    which answers for it when it can't: here, the Pi by the router is away."""
    bus = FakeBus()
    for t in ("ovos.home.find", "ovos.home.get", "ovos.home.set", "ovos.home.room.get", "ovos.home.device.get"):
        bus.on(t, lambda m: bus.emit(m.response({"ok": False, "error": {
            "code": PEER["code"], "message": "…", "peer": "Pi by the router"}})))
    PEER["code"] = "peer_unavailable"
    monkeypatch.setattr(sk.OVOSSkill, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(sk.OVOSSkill, "__del__", lambda self: None, raising=False)
    s = sk.HomeSkill()
    monkeypatch.setattr(sk.HomeSkill, "bus", bus, raising=False)
    monkeypatch.setattr(sk.HomeSkill, "lang", "da-DK", raising=False)
    monkeypatch.setattr(sk.HomeSkill, "dialog_renderer", None, raising=False)
    s.speak_dialog = MagicMock()
    s.speak = MagicMock()
    s.get_response = MagicMock(return_value=None)
    s.heard = {}
    return s


def test_says_which_device_isnt_answering(borrowed):
    borrowed.handle_turn_on(msg("standerlampen"))
    assert said(borrowed) == [("peer_unavailable", {"peer": "Pi by the router"})]


def test_says_what_this_device_may_not(borrowed):
    PEER["code"] = "not_allowed"
    borrowed.handle_turn_off(msg("lyset"))
    assert said(borrowed) == [("not_allowed", {"peer": "Pi by the router"})]


def test_an_emkay_with_no_home_goes_straight_to_home_assistant(monkeypatch):
    """No home here and none borrowed: the sentence goes to Home Assistant's
    Assist at once, not after waiting for a home that isn't there."""
    bus = FakeBus()
    bus.on("ovos.assist.process", lambda m: bus.emit(m.response({"speech": "Slukket lyset i stuen"})))
    monkeypatch.setattr(sk.OVOSSkill, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(sk.OVOSSkill, "__del__", lambda self: None, raising=False)
    s = sk.HomeSkill()
    monkeypatch.setattr(sk.HomeSkill, "bus", bus, raising=False)
    monkeypatch.setattr(sk.HomeSkill, "lang", "da-DK", raising=False)
    s.speak_dialog, s.speak = MagicMock(), MagicMock()
    t = time.monotonic()
    s.handle_turn_off(msg("lyset i stuen"))
    assert time.monotonic() - t < 2
    s.speak.assert_called_once_with("Slukket lyset i stuen")
    assert said(s) == []


def test_start_knows_the_names_that_can_be_started(skill, monkeypatch, tmp_path):
    """ "start {thing}" is only for the things and scenes there are: "start a timer" isn't one (#11)."""
    lines = {}
    intents = MagicMock(registered_intents=[("turn_on", {})])
    intents.register_padatious_intent = lambda name, path, lang: lines.__setitem__(
        lang, (name, open(path, encoding="utf-8").read().splitlines()))
    monkeypatch.setattr(sk.HomeSkill, "native_langs", ["da-DK", "en-US"], raising=False)
    monkeypatch.setattr(sk.HomeSkill, "file_system", MagicMock(path=str(tmp_path)), raising=False)
    monkeypatch.setattr(sk.HomeSkill, "skill_id", "home.test", raising=False)
    monkeypatch.setattr(sk.HomeSkill, "res_dir", str(sk.LOCALE.parent), raising=False)
    monkeypatch.setattr(sk.HomeSkill, "intent_service", intents, raising=False)
    monkeypatch.setattr(sk, "ResourceFile", lambda folder, name: MagicMock(file_path=sk.LOCALE / folder / name))
    skill.load_lang = lambda _, lang: MagicMock(types=MagicMock(intent=lang, vocabulary=lang))
    skill.add_event = MagicMock()
    skill._start_names, skill._start_handler = {}, False
    skill._know_what_starts()
    name, said_da = lines["da-DK"]
    assert name == "home.test:start" and "start støvsugeren" in said_da and not any("{" in ln for ln in said_da)
    home = {"scenes": [{"id": "s1", "name": "Filmaften"}],
            "devices": [{"id": "d1", "name": "Robert", "kind": "vacuum", "aliases": ["Robbie"]},
                        {"id": "d2", "name": "Loftlampe", "kind": "light"}]}
    skill.handle_home_seen(Message("ovos.home.get.response", home))
    said_da = lines["da-DK"][1]
    assert {"start filmaften", "start robert", "start robbie", "start støvsugeren"} <= set(said_da)
    assert "start loftlampe" not in said_da
    lines.clear()
    skill.handle_home_seen(Message("ovos.home.get.response", home))
    assert not lines                                            # nothing new: nothing to train
    turned_on = []
    skill.handle_turn_on = lambda m: turned_on.append(m.data["thing"])
    skill.handle_start(msg(utterance="start filmaften"))
    skill.handle_start(msg(utterance="Start støvsugeren"))
    assert turned_on == ["filmaften", "støvsugeren"]
