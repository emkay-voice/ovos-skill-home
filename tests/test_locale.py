"""Every language: the intents match what they should, the texts are all there."""
import json
import re
from pathlib import Path

import pytest
from padacioso import IntentContainer
from padacioso.bracket_expansion import expand_parentheses

import ovos_skill_home

ROOT = Path(ovos_skill_home.__file__).resolve().parent / "locale"
LANGS = sorted(p.name for p in ROOT.iterdir())
INTENTS = sorted(p.stem for p in (ROOT / "en-US").glob("*.intent"))
DIALOGS = sorted(p.stem for p in (ROOT / "en-US").glob("*.dialog"))
FILL = {"thing": "kitchen lamp", "value": "40", "color": "blue"}
FILL_LANG = {"da-DK": {"thing": "køkkenlampen", "color": "blå"},
             "sv-SE": {"thing": "kökslampan", "color": "blå"}, "nb-NO": {"thing": "kjøkkenlampen", "color": "blå"}}
#: a sentence one intent catches that the handler hands on: "dim the kitchen to 40 percent"
HANDED_ON = {"brightness": {"dimmer", "brighter"}, "colder": {"dimmer"}, "warmer": {"brighter"}}
EXAMPLES = ["turn_on", "turn_off", "brightness", "heat_set", "temperature", "close", "which_on"]


def lines(lang, name, ext):
    return [ln.strip() for ln in (ROOT / lang / f"{name}.{ext}").read_text(encoding="utf-8").splitlines()
            if ln.strip()]


def container(lang):
    c = IntentContainer()
    for name in INTENTS:
        c.add_intent(name, lines(lang, name, "intent"))
    return c


def fill(template, lang):
    values = {**FILL, **FILL_LANG.get(lang, {})}
    return re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], template)


def test_all_emkay_languages():
    assert LANGS == ["ca-ES", "da-DK", "de-DE", "en-US", "es-ES", "eu-ES", "fr-FR", "gl-ES",
                     "it-IT", "nb-NO", "nl-NL", "pt-BR", "pt-PT", "sv-SE"]


@pytest.mark.parametrize("lang", LANGS)
def test_same_files_everywhere(lang):
    names = {p.name for p in (ROOT / lang).iterdir()}
    assert names == {p.name for p in (ROOT / "en-US").iterdir()}, lang


@pytest.mark.parametrize("lang", LANGS)
def test_every_phrase_finds_its_own_intent(lang):
    c = container(lang)
    for name in INTENTS:
        for template in lines(lang, name, "intent"):
            for utt in expand_parentheses(template):
                got = c.calc_intent(fill(utt, lang))
                assert got["name"] == name or got["name"] in HANDED_ON.get(name, ()), f"{lang}: {fill(utt, lang)!r} went to {got['name']}, not {name}"


@pytest.mark.parametrize("lang", LANGS)
def test_dialogs_keep_their_values(lang):
    for name in DIALOGS:
        mine, english = lines(lang, name, "dialog"), lines("en-US", name, "dialog")
        assert mine, f"{lang}/{name}.dialog is empty"
        wanted = set(re.findall(r"\{(\w+)\}", " ".join(english)))
        for ln in mine:
            assert set(re.findall(r"\{(\w+)\}", ln)) <= wanted | {"name"}, f"{lang}/{name}: {ln}"


@pytest.mark.parametrize("lang", LANGS)
def test_skill_json_and_colours(lang):
    data = json.loads((ROOT / lang / "skill.json").read_text(encoding="utf-8"))
    assert data["skill_id"] == "ovos-skill-home.emkay-voice" and data["author"] == "emkay-voice"
    assert data["name"] and data["description"] and data["tags"] and len(data["examples"]) == len(EXAMPLES)
    c = container(lang)
    for example, name in zip(data["examples"], EXAMPLES):
        utt = re.sub(r"[?.!¿¡]", "", example.lower())
        assert c.calc_intent(utt)["name"] in {name} | HANDED_ON.get(name, set()), f"{lang}: example {example!r} went to {c.calc_intent(utt)['name']}"
    colours = json.loads((ROOT / lang / "colors.json").read_text(encoding="utf-8"))
    assert len(colours) >= 8
    for v in colours.values():
        assert v in ("warm", "cold", "white") or (isinstance(v, list) and 0 <= v[0] <= 360 and 0 <= v[1] <= 100)
    for voc in ("all", "or", "and", "to", "heat", "in"):
        assert lines(lang, voc, "voc")
