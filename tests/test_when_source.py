"""The home as a source for rules said to ovos-skill-when: "when the front
door opens …", "when it gets colder than 18 degrees in the living room …",
"… and the light is off"."""
import time

from ovos_bus_client.message import Message

import ovos_skill_home.when_source as ws
from test_skill import house, skill, state  # noqa: F401  (fixtures)

CTX = {"session": {"session_id": "test", "site_id": "unknown", "lang": "da-DK"}}


def wired(skill):
    bus = skill.bus
    for t, h in (("ovos.home.changed", skill.handle_home_changed),):
        bus.on(t, h)
    skill.watched, skill._states = {}, {}
    fired = []
    bus.on("ovos.when.triggered", lambda m: fired.append(m.data["rule_id"]))
    return fired


def trigger(skill, *candidates):
    out = []
    skill.bus.on("ovos.when.trigger.parse.response", lambda m: out.append(m.data))
    skill.handle_when_trigger(Message("ovos.when.trigger.parse",
                                      {"token": "t", "lang": "da-DK", "candidates": list(candidates)}, CTX))
    return out


def condition(skill, text):
    out = []
    skill.bus.on("ovos.when.condition.parse.response", lambda m: out.append(m.data))
    skill.handle_when_condition(Message("ovos.when.condition.parse", {"token": "t", "lang": "da-DK", "text": text}, CTX))
    return out


def check(skill, cond):
    out = []
    skill.bus.on("ovos.when.condition.check.response", lambda m: out.append(m.data["ok"]))
    skill.handle_when_check(Message("ovos.when.condition.check", {"token": "t", "source": "home", "condition": cond}))
    return out[-1]


def watch(skill, rule_id, trig):
    skill.handle_when_watch(Message("ovos.when.watch", {"rule_id": rule_id, "source": "home", "trigger": trig}))


def wait(cond, secs=2.0):
    end = time.time() + secs
    while not cond() and time.time() < end:
        time.sleep(0.02)
    return cond()


def test_every_language_reads_a_door_opening():
    for lang in ("en-US", "da-DK", "de-DE", "sv-SE", "fr-FR", "es-ES", "it-IT", "nl-NL", "pt-PT"):
        texts = ws.phrases(lang)
        assert set(texts["triggers"]) == {"opens", "closes", "motion", "pressed", "on", "off", "below", "above"}
        assert set(texts["conditions"]) == {"is_on", "is_off", "is_open", "is_closed", "below", "above"}
    assert ws.read("the front door opens", ws.phrases("en-US")["triggers"]) == ("opens", "the front door", None)
    assert ws.read("det bliver koldere end 18 grader i stuen", ws.phrases("da-DK")["triggers"]) == ("below", "stuen", "18")
    assert ws.read("lyset i køkkenet er slukket", ws.phrases("da-DK")["conditions"]) == ("is_off", "lyset i køkkenet", None)


def test_hysteresis():
    t = {"kind": "below", "value": 18}
    assert ws.crossed(t, 19, 17.9, True) == (True, False)
    assert ws.crossed(t, 17.9, 18.2, False) == (False, False)      # wobbling around the line
    assert ws.crossed(t, 18.2, 17.8, False) == (False, False)
    assert ws.crossed(t, 17.8, 18.6, False) == (False, True)       # back over: armed again
    assert ws.crossed(t, 18.6, 17, True) == (True, False)


def test_a_door_opening_is_a_trigger_that_fires(skill):
    fired = wired(skill)
    got = trigger(skill, "hoveddøren åbner og lyset er slukket", "hoveddøren åbner")
    assert got and got[0]["index"] == 1
    trig = got[0]["trigger"]
    assert trig["kind"] == "event" and trig["type"] == "contact.opened" and trig["devices"][0].endswith("door")
    watch(skill, "r1", trig)
    skill.brand.event("contact.opened", "door")
    assert wait(lambda: fired == ["r1"])
    skill.handle_when_unwatch(Message("ovos.when.unwatch", {"rule_id": "r1", "source": "home"}))
    skill.brand.event("contact.opened", "door")
    time.sleep(0.1)
    assert fired == ["r1"]


def test_unknown_things_are_not_claimed(skill):
    wired(skill)
    assert trigger(skill, "rumskibet åbner") == []
    assert trigger(skill, "sofie kommer hjem") == []
    assert condition(skill, "rumskibet er tændt") == []


def test_temperature_crossing_fires_once(skill):
    fired = wired(skill)
    got = trigger(skill, "det bliver koldere end 18 grader i stuen")
    trig = got[0]["trigger"]
    assert trig["kind"] == "below" and trig["value"] == 18.0 and trig["devices"]
    watch(skill, "cold", trig)
    for d in trig["devices"]:
        skill.brand.update(d.split(":")[-1], {"temperature": 17.0})
    assert wait(lambda: fired == ["cold"])
    for d in trig["devices"]:
        skill.brand.update(d.split(":")[-1], {"temperature": 16.5})
    time.sleep(0.1)
    assert fired == ["cold"]                                   # still cold: not again


def test_a_light_turning_on_is_a_trigger(skill):
    fired = wired(skill)
    trig = trigger(skill, "standerlampen tændes")[0]["trigger"]
    assert trig == {"kind": "state", "key": "on", "value": True, "devices": trig["devices"]}
    watch(skill, "lamp", trig)
    skill.handle_turn_on(Message("intent", {"thing": "standerlampen", "utterance": "standerlampen"}, CTX))
    assert wait(lambda: fired == ["lamp"])


def test_conditions_are_checked_now(skill):
    wired(skill)
    cond = condition(skill, "standerlampen er slukket")[0]["condition"]
    assert cond["kind"] == "is_off"
    assert check(skill, cond) is (not state(skill, "floor")["on"])
    skill.handle_turn_on(Message("intent", {"thing": "standerlampen", "utterance": "standerlampen"}, CTX))
    assert check(skill, cond) is False
    warm = condition(skill, "der er over 15 grader i stuen")[0]["condition"]
    assert warm["kind"] == "above" and check(skill, warm) is True


def test_the_home_introduces_itself(skill):
    out = []
    skill.bus.on("ovos.when.sources.describe.response", lambda m: out.append(m.data))
    skill.handle_when_describe(Message("ovos.when.sources.describe", {"token": "d", "lang": "da-DK"}))
    assert out == [{"token": "d", "source": "home",
                    "examples": ["når hoveddøren åbner", "når det bliver koldere end 18 grader i stuen"]}]
    for lang in ("en-US", "de-DE", "eu-ES"):
        assert len(ws.phrases(lang)["examples"]) == 2
