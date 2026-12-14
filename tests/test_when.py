"""Said for later (ovos-skill-when): the command is prepared now – found,
asked about, refused – and nothing in the house changes yet."""
from ovos_bus_client.message import Message

from test_skill import house, skill, state  # noqa: F401  (fixtures)


def prepare(skill, intent, **data):
    answers = []
    skill.bus.on("ovos.when.prepare.response", lambda m: answers.append(m.data))
    skill.skill_id = "ovos-skill-home.emkay-voice"
    ctx = {"session": {"session_id": "test", "site_id": "unknown", "lang": "da-DK"}}
    skill.handle_when_prepare(Message("ovos.when.prepare", {
        "token": "t1", "skill_id": "ovos-skill-home.emkay-voice", "utterance": data.get("thing", ""),
        "lang": "da-DK", "kind": "once",
        "message": {"type": f"ovos-skill-home.emkay-voice:{intent}", "data": data}}, ctx))
    return answers


def test_found_now_and_kept_for_later(skill):
    before = state(skill, "floor")["on"]
    answers = prepare(skill, "turn_on.intent", thing="standerlampen")
    assert answers[0] == {"token": "t1", "wait": True}
    kept = answers[-1]["message"]
    assert kept["type"] == "ovos.home.set" and kept["data"]["set"] == {"on": True}
    assert kept["data"]["target"]["devices"][0].endswith("floor")
    assert state(skill, "floor")["on"] == before          # nothing happened yet
    assert not skill.speak_dialog.called                   # and nothing was said


def test_kept_message_does_it_at_the_time(skill):
    kept = prepare(skill, "turn_on.intent", thing="standerlampen")[-1]["message"]
    skill.bus.emit(Message(kept["type"], kept["data"]))
    assert state(skill, "floor")["on"] is True


def test_heat_is_kept_with_its_value(skill):
    kept = prepare(skill, "heat_set.intent", thing="stuen", value="21")[-1]["message"]
    assert kept["data"]["set"] == {"target_temperature": 21.0}


def test_not_found_is_said_now(skill):
    answer = prepare(skill, "turn_on.intent", thing="rumskibet")[-1]
    assert "refuse" in answer and "message" not in answer


def test_which_one_is_asked_now(skill):
    skill.get_response.return_value = "den i køkkenet"
    kept = prepare(skill, "turn_on.intent", thing="loftlampen")[-1]["message"]
    assert skill.get_response.call_args.args[0] == "which"
    assert kept["data"]["target"]["devices"][0].endswith("kitchen_ceiling")


def test_other_skills_are_left_alone(skill):
    answers = []
    skill.bus.on("ovos.when.prepare.response", lambda m: answers.append(m.data))
    skill.skill_id = "ovos-skill-home.emkay-voice"
    skill.handle_when_prepare(Message("ovos.when.prepare", {"token": "x", "skill_id": "someone-else",
                                                            "message": {"type": "a:turn_on.intent"}}))
    assert answers == []
