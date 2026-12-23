"""Every language: the intents match what they should, the texts are all there."""
import json
import re
from pathlib import Path

import pytest
from padacioso import IntentContainer
from padacioso.bracket_expansion import expand_parentheses

import ovos_skill_home

ROOT = Path(ovos_skill_home.__file__).resolve().parent / "locale"
#: Emkay's languages (emkay-voice/design's languages.json) have every text. Other
#: languages come one file at a time from OVOS Localize, so they may be partial.
LANGS = ["ca-ES", "da-DK", "de-DE", "en-US", "es-ES", "eu-ES", "fr-FR", "gl-ES", "it-IT", "nb-NO", "nl-NL",
         "pt-BR", "pt-PT", "sv-SE"]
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
    for voc in ("all", "or", "and", "to", "heat", "in", "not_home", "appliance"):
        assert lines(lang, voc, "voc")


#: sentences the home took from the volume, the alarms and the parrot (#11)
OTHERS = {
    "ca-ES": ["apuja el volum, si us plau", "posa el volum al 15 per cent", "engega el mode lloro"],
    "da-DK": ["skru op for lydstyrken, tak", "sæt en timer til tyve minutter", "slå papegøjetilstand til",
              "sæt en påmindelse til i aften klokken otte", "slå lydløs fra"],
    "de-DE": ["dreh die Lautstärke ein bisschen hoch", "mach den Ton wieder an", "starte bitte den Papageienmodus"],
    "en-US": ["set the volume level to low please", "turn the parrot off", "set an alarm to play the news at 6"],
    "es-ES": ["sube un poquito el volumen", "apaga el modo loro", "activa o desactiva el silencio"],
    "eu-ES": ["igo pixka bat bolumena", "itzali loro-modua", "piztu berriro soinua"],
    "fr-FR": ["mets le son à 15 pour cent", "éteins le mode perroquet", "lance un compte à rebours de 20 minutes"],
    "gl-ES": ["sube o volume, por favor", "apaga o modo papagaio", "baixa a prioridade da miña alarma"],
    "it-IT": ["alza il volume fino in fondo", "spegni la modalità pappagallo"],
    "nl-NL": ["zet het volume op hoog alsjeblieft", "zet een timer op tien minuten", "zet papegaaimodus aan"],
    "pt-BR": ["aumenta um pouquinho o volume", "liga o som de novo", "liga um timer de meia hora pra mim"],
    "pt-PT": ["põe o próximo temporizador a acabar mais cedo", "liga lá o modo papagaio", "aumenta o volume todo"],
    "sv-SE": ["skruva upp volymen så högt det går", "stäng av papegojläget", "sätt min timer till prioritet 5"],
}


def says_another(lang, text):
    """As Padatious reads an intent's blacklist: a whole word or phrase."""
    return any(re.search(rf"\b{re.escape(w.lower())}\b", text.lower()) for w in lines(lang, "not_home", "voc"))


@pytest.mark.parametrize("lang", sorted(OTHERS))
def test_other_skills_keep_their_sentences(lang):
    for said in OTHERS[lang]:
        assert says_another(lang, said), said


@pytest.mark.parametrize("lang", LANGS)
def test_the_homes_own_sentences_are_not_anothers(lang):
    for name in INTENTS:
        for template in lines(lang, name, "intent"):
            for utt in expand_parentheses(template):
                assert not says_another(lang, fill(utt, lang)), utt
    for thing in lines(lang, "appliance", "voc"):
        assert not says_another(lang, thing), thing
    # "timer" is hours in Danish and Norwegian: "in two hours" is still for the home
    assert not says_another("da-DK", "tænd lampen om to timer") and not says_another("nb-NO", "slå på lampen om to timer")
