"""The home by voice: lights, heat, blinds and what's happening in the house.

The skill is only the voice. The home itself – every brand, the rooms, the
names – is ovos-PHAL-plugin-home, and the skill talks to it over the bus
(``ovos.home.*``, its SPEC.md):

* it hands the name the user said to ``ovos.home.find``, with the OVOS
  device's ``site_id``, so "the light" means the room the device stands in;
* when two things are equally likely it asks which, and remembers the answer
  as an alias when that adds something;
* it sets things with ``ovos.home.set`` and starts scenes;
* it says what happens in the house (``ovos.home.event``) – alarms on every
  OVOS device, the rest where it is turned on.

When the home doesn't know the thing and the device is linked to Home
Assistant (ovos-assist-pipeline-plugin's link), the sentence goes to Home
Assistant's Assist instead, so nothing is lost by having both.

Said for later ("turn on the heat in the car in an hour", ovos-skill-when),
the command is prepared when it is said: the handler runs dry – the thing is
found now, "which one?" is asked now, "I can't find it" is said now – and
the ``ovos.home.set`` it would have sent is what gets sent at the time.

It is also the source for rules about the home: "when the front door opens,
…", "when the temperature in the living room goes below 18 degrees, …",
"… and the light is off" (when_source.py).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

from ovos_bus_client.message import Message
from ovos_bus_names import add_event_both
from ovos_bus_client.session import SessionManager
from ovos_workshop.decorators import intent_handler
from ovos_workshop.resource_files import ResourceFile
from ovos_workshop.skills import OVOSSkill

from . import when_source

#: how long to wait for the home's answer
TIMEOUT = 3.0
#: how long to wait for Home Assistant's Assist
ASSIST_TIMEOUT = 10.0
#: how much "turn it up/down" changes, in percent and in degrees
STEP = 25
HEAT_STEP = 1.0
LOCALE = Path(__file__).resolve().parent / "locale"
#: "turn up {thing}" also fits "turn up the volume": a sentence with one of
#: these words (not_home.voc) is another skill's
NOT_HOME = ["not_home"]
#: what is started by its own name: "start Robert", besides the scenes
STARTED = {"vacuum", "fan", "air_purifier", "outlet", "switch", "other"}
#: when the home is borrowed from another device (ovos-PHAL-plugin-peers) and
#: that device can't help, peers answers for it: which dialog says so
PEER_ERRORS = {"peer_unavailable": "peer_unavailable", "peer_timeout": "peer_timeout",
               "not_allowed": "not_allowed"}
#: one turn: what was said about a device isn't said again within this (s)
SAID_JUST_NOW = 5.0
#: is there a home at all? A local one, or one borrowed through peers, answers
#: within this (s); the answer is remembered for HOME_SEEN_FOR (s)
HOME_PROBE = 0.8
HOME_SEEN_FOR = 30.0
#: intents that change something, and so can be planned for later (ovos-skill-when)
PREPARABLE = {
    "start.intent": "handle_start", "turn_on.intent": "handle_turn_on", "turn_off.intent": "handle_turn_off",
    "brightness.intent": "handle_brightness", "brighter.intent": "handle_brighter",
    "dimmer.intent": "handle_dimmer", "color.intent": "handle_color",
    "heat_set.intent": "handle_heat_set", "warmer.intent": "handle_warmer",
    "colder.intent": "handle_colder", "open.intent": "handle_open", "close.intent": "handle_close",
}
#: what a dry run may say that means "this can't be planned" – said now, not later
REFUSALS = {"not_found", "no_room", "no_value", "no_color", "cant"}
#: what is sent to the home, and so is kept for later instead
CHANGES = ("ovos.home.set", "ovos.home.scene.activate")

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def number(text: str, lang: str) -> Optional[float]:
    """A number said in digits ("21,5") or in words ("fifty")."""
    if not text:
        return None
    m = _NUMBER.search(text)
    if m:
        return float(m.group().replace(",", "."))
    try:
        from ovos_number_parser import extract_number
        n = extract_number(text, lang=lang)
    except Exception:  # noqa: BLE001 - a language the parser doesn't have
        n = None
    return float(n) if n not in (None, False) else None


def locale_file(lang: str, name: str) -> Optional[Path]:
    """The skill's own file for a language: da-DK, then any da-*, then en-US."""
    for cand in [lang, *sorted(p.name for p in LOCALE.iterdir() if p.name.split("-")[0] == lang.split("-")[0]),
                 "en-US"]:
        f = LOCALE / cand / name
        if f.is_file():
            return f
    return None


class HomeSkill(OVOSSkill):
    #: what was last said about a device the home is borrowed from, and when
    _peer_said = (None, -1e9)
    #: (is there a home, when that was found out)
    _home_seen = (False, -1e9)
    #: while a command is prepared for later: what it would send and say
    _dry = None

    def initialize(self):
        #: the last utterance from each OVOS device, to answer it there later
        self.heard: dict[str, Message] = {}
        add_event_both(self, "recognizer_loop:utterance", self._remember_device)   # and ovos.utterance.handle, once
        self.add_event("ovos.home.event", self.handle_home_event)
        self.add_event("ovos.when.prepare", self.handle_when_prepare)
        # a source for rules said to ovos-skill-when
        self.watched: dict[str, dict] = {}
        self._states: dict[str, dict] = {}
        for msg_type, handler in (("trigger.parse", self.handle_when_trigger),
                                  ("condition.parse", self.handle_when_condition),
                                  ("watch", self.handle_when_watch),
                                  ("unwatch", self.handle_when_unwatch),
                                  ("condition.check", self.handle_when_check),
                                  ("sources.describe", self.handle_when_describe)):
            self.add_event("ovos.when." + msg_type, handler)
        self.add_event("ovos.home.changed", self.handle_home_changed)
        self.bus.emit(Message("ovos.when.source.ready", {"source": when_source.SOURCE}))
        # "start {thing}" only with the names of things one starts
        self._start_names: dict[str, list[str]] = {}
        self._start_handler = False
        self._know_what_starts()
        self.add_event("ovos.home.updated", self.handle_home_updated)
        self.add_event("ovos.home.get.response", self.handle_home_seen)
        self.bus.emit(Message("ovos.home.get"))

    # ---- talking to the home ------------------------------------------------

    def _ask(self, msg_type: str, data: dict, message: Optional[Message] = None,
             timeout: float = TIMEOUT) -> Optional[dict]:
        if self._dry is not None and msg_type in CHANGES:
            self._dry["sent"].append({"type": msg_type, "data": data})
            return {"ok": True}
        msg = (message.forward(msg_type, data) if message else Message(msg_type, data))
        reply = self.bus.wait_for_response(msg, timeout=timeout)
        answer = reply.data if reply else None
        error = (answer or {}).get("error")
        if isinstance(error, dict) and error.get("code") in PEER_ERRORS:
            # the home is borrowed from another device (ovos-PHAL-plugin-peers),
            # and that device didn't answer or doesn't allow it: say which
            self._peer_trouble(error)
            return None
        return answer

    def _peer_trouble(self, error: dict) -> None:
        now = time.monotonic()
        said = (error.get("code"), error.get("peer"))
        if said != self._peer_said[0] or now - self._peer_said[1] > SAID_JUST_NOW:
            self.speak_dialog(PEER_ERRORS[error["code"]], {"peer": error.get("peer") or ""})
        self._peer_said = (said, now)

    def _no_home(self) -> None:
        """The home didn't answer - unless it was just said which device didn't."""
        if self._dry is not None:
            self._dry["no_home"] = True
            return
        if time.monotonic() - self._peer_said[1] > SAID_JUST_NOW:
            self.speak_dialog("no_home")

    def _site(self, message: Message) -> Optional[str]:
        try:
            return SessionManager.get(message).site_id
        except Exception:  # noqa: BLE001
            return None

    def _lang(self, message: Message) -> str:
        try:
            return SessionManager.get(message).lang or self.lang
        except Exception:  # noqa: BLE001
            return self.lang

    def _words(self, message: Message, name: str) -> list[str]:
        f = locale_file(self._lang(message), name)
        if not f:
            return []
        return [w.strip().casefold() for w in f.read_text(encoding="utf-8").splitlines() if w.strip()]

    def _says_all(self, message: Message, text: str) -> bool:
        words = set(re.findall(r"\w+", (text or "").casefold()))
        return bool(words & set(self._words(message, "all.voc")))

    def _find(self, message: Message, text: str, kind: Optional[str] = None) -> Optional[dict]:
        """What the user meant: {"id", "type", "name"} – asking back if unsure.

        None when the home didn't answer, {} when nothing matched (and nothing
        was said yet: the caller decides).
        """
        site = self._site(message)
        found = self._ask("ovos.home.find", {"text": text or "", "kind": kind, "site_id": site}, message)
        if found is None:
            return None
        if found.get("match"):
            return {"id": found["match"], "type": found["type"]}
        candidates = found.get("candidates") or []
        if not candidates:
            return {}
        choice = self._which(message, candidates)
        if choice is None:
            return {"asked": True}
        # remember what the user called it, when that tells more than its name
        if choice["type"] == "device" and text and not self._same_name(text, choice["name"]):
            self._ask("ovos.home.device.update", {"id": choice["id"], "add_alias": text}, message)
        return {"id": choice["id"], "type": choice["type"]}

    @staticmethod
    def _same_name(text: str, name: str) -> bool:
        a, b = re.findall(r"\w+", text.casefold()), re.findall(r"\w+", name.casefold())
        return len(a) == len(b) and all(x.startswith(y[:4]) or y.startswith(x[:4]) for x, y in zip(a, b))

    def _which(self, message: Message, candidates: list[dict]) -> Optional[dict]:
        rooms = self._room_names(message)
        names = [self._spoken(c, rooms) for c in candidates]
        options = self._join(message, names, "or")
        reply = self.get_response("which", {"options": options}, num_retries=0)
        if not reply:
            return None
        said = set(re.findall(r"\w+", reply.casefold()))
        best, best_score = None, 0
        for c, spoken in zip(candidates, names):
            words = set(re.findall(r"\w+", spoken.casefold()))
            score = sum(1 for w in words for s in said if s.startswith(w[:4]) or w.startswith(s[:4]))
            if score > best_score:
                best, best_score = c, score
        if best is None:
            # "the first one" / "the second one" – or a number
            n = number(reply, self._lang(message))
            if n and 1 <= int(n) <= len(candidates):
                best = candidates[int(n) - 1]
        return best

    def _room_names(self, message: Message) -> dict:
        home = self._ask("ovos.home.get", {}, message) or {}
        return {r["id"]: r["name"] for r in home.get("rooms", [])}

    def _spoken(self, candidate: dict, rooms: dict) -> str:
        room = rooms.get(candidate.get("room") or "")
        if room and candidate.get("type") != "room":
            return self.dialog_renderer.render("in_room", {"name": candidate["name"], "room": room}) \
                if self.dialog_renderer else f'{candidate["name"]} ({room})'
        return candidate["name"]

    def _join(self, message: Message, items: list[str], word: str) -> str:
        if len(items) <= 1:
            return "".join(items)
        joiner = (self._words(message, f"{word}.voc") or [word])[0]
        return f'{", ".join(items[:-1])} {joiner} {items[-1]}'

    def _name_of(self, message: Message, found: dict) -> str:
        kind = found.get("type")
        if kind == "room":
            room = self._ask("ovos.home.room.get", {"id": found["id"]}, message) or {}
            return (room.get("room") or {}).get("name", "")
        if kind == "device":
            dev = self._ask("ovos.home.device.get", {"id": found["id"]}, message) or {}
            return (dev.get("device") or {}).get("name", "")
        home = self._ask("ovos.home.get", {}, message) or {}
        return next((s["name"] for s in home.get("scenes", []) if s["id"] == found["id"]), "")

    def _target(self, found: dict, kind: Optional[str]) -> dict:
        if found["type"] == "room":
            t = {"rooms": [found["id"]]}
            if kind:
                t["kind"] = kind
            return t
        return {"devices": [found["id"]]}

    def _set(self, message: Message, target: dict, set_: Optional[dict] = None,
             change: Optional[dict] = None) -> Optional[dict]:
        data = {"target": target}
        if set_:
            data["set"] = set_
        if change:
            data["change"] = change
        return self._ask("ovos.home.set", data, message)

    def _assist(self, message: Message) -> bool:
        """Hand the sentence to Home Assistant's Assist, if the device is linked."""
        utterance = message.data.get("utterance", "")
        if not utterance:
            return False
        if self._dry is not None:
            # linked to Home Assistant: it gets the sentence at the time, so
            # there is nothing to prepare; not linked: "I can't find it" now
            msg = message.forward("ovos.assist.ping", {})
            reply = self.bus.wait_for_response(msg, "ovos.assist.available", timeout=HOME_PROBE)
            if reply and reply.data.get("available"):
                self._dry["assist"] = True
                return True
            return False
        reply = self._ask("ovos.assist.process", {"utterance": utterance, "lang": self._lang(message)},
                          message, timeout=ASSIST_TIMEOUT)
        if not reply or not reply.get("speech"):
            return False
        self.speak(reply["speech"])
        return True

    def _home_here(self, message: Message) -> bool:
        """Is there a home to ask - here, or borrowed from another device? An
        Emkay on its own has none: then the sentence goes to Home Assistant
        at once (when linked), without waiting for a home that isn't there."""
        seen, when = self._home_seen
        if time.monotonic() - when < HOME_SEEN_FOR:
            return seen
        msg = message.forward("ovos.home.get", {}) if message else Message("ovos.home.get", {})
        reply = self.bus.wait_for_response(msg, timeout=HOME_PROBE)
        # peers answers for a lender that is away: that is a home, just not now
        seen = reply is not None
        self._home_seen = (seen, time.monotonic())
        return seen

    def _resolve(self, message: Message, kind: Optional[str] = None,
                 fallback_kind: Optional[str] = "light") -> Optional[dict]:
        """The thing the sentence is about, or None when something was said already."""
        text = message.data.get("thing", "") or ""
        if not self._home_here(message):
            if not self._assist(message):
                self._no_home()
            return None
        found = self._find(message, text, kind)
        if found is None:
            self._no_home()
            return None
        if found.get("asked"):
            return None
        if not found and fallback_kind and fallback_kind != kind:
            found = self._find(message, text, fallback_kind) or {}
            kind = fallback_kind if found else kind
            if found.get("asked"):
                return None
        if not found:
            if not self._assist(message):
                if text:
                    self.speak_dialog("not_found", {"thing": text})
                else:
                    self.speak_dialog("no_room")
            return None
        found["kind"] = kind
        found["name"] = self._name_of(message, found)
        return found

    def _report(self, message: Message, result: Optional[dict], dialog: str, data: dict) -> None:
        if result is None:
            self._no_home()
        elif result.get("ok"):
            self.speak_dialog(dialog, data)
        elif any(r.get("error") == "not_supported" for r in result.get("results", [])):
            self.speak_dialog("cant", data)
        else:
            self.speak_dialog("failed", data)

    # ---- on and off ---------------------------------------------------------

    def _on_off(self, message: Message, on: bool):
        text = message.data.get("thing", "") or ""
        if self._says_all(message, text):
            result = self._set(message, {"all": True, "kind": "light"}, {"on": on})
            return self._report(message, result, "all_on" if on else "all_off", {})
        found = self._resolve(message)
        if not found:
            return
        if found["type"] == "scene":
            if on:
                result = self._ask("ovos.home.scene.activate", {"id": found["id"]}, message)
                return self._report(message, result, "scene", {"name": found["name"]})
            return self.speak_dialog("cant", {"name": found["name"]})
        kind = found.get("kind") or ("light" if found["type"] == "room" else None)
        result = self._set(message, self._target(found, kind), {"on": on})
        self._report(message, result, "on" if on else "off", {"name": found["name"]})

    @intent_handler("turn_on.intent", voc_blacklist=NOT_HOME)
    def handle_turn_on(self, message):
        self._on_off(message, True)

    def handle_home_updated(self, message):
        """Things or scenes came, went or got new names."""
        self.bus.emit(message.forward("ovos.home.get", {}))

    def handle_home_seen(self, message):
        home = message.data
        if home.get("devices") is None and home.get("scenes") is None:
            return
        self._know_what_starts([n for thing in [*(home.get("scenes") or []),
                                                *(d for d in home.get("devices") or [] if d.get("kind") in STARTED)]
                                for n in [thing.get("name"), *(thing.get("aliases") or [])] if n])

    def _know_what_starts(self, names=()):
        """Fill start.intent ("start {thing}") with appliance.voc and the home's own names.

        Wide open it took "start a timer for five minutes" and "start the parrot mode"."""
        registered = [name for name, _ in list(self.intent_service.registered_intents)]
        # an older ovos-workshop has the file's ending in the intent's name
        intent = f"{self.skill_id}:start" + (".intent" if "turn_on.intent" in registered else "")
        own = {" ".join(re.findall(r"[\w'-]+", n.casefold())) for n in names} - {""}
        for lang in self.native_langs:
            types = self.load_lang(self.res_dir, lang).types
            template = ResourceFile(types.intent, "start.intent").file_path
            things = ResourceFile(types.vocabulary, "appliance.voc").file_path
            if not template or not things:
                continue
            read = lambda f: [ln.strip() for ln in Path(f).read_text(encoding="utf-8").splitlines() if ln.strip()]
            known = sorted({*read(things), *own})
            if known == self._start_names.get(lang):
                continue
            self._start_names[lang] = known
            path = Path(self.file_system.path) / f"start_{lang}.intent"
            path.write_text("\n".join(ln.replace("{thing}", n) for ln in read(template) for n in known) + "\n",
                            encoding="utf-8")
            self.intent_service.register_padatious_intent(intent, str(path), lang)
        if self._start_names and not self._start_handler:
            self._start_handler = True
            self.add_event(intent, self.handle_start, "mycroft.skill.handler", activation=True, is_intent=True)

    def handle_start(self, message):
        """"Start the vacuum", "start movie night": the name is in the sentence."""
        said = (message.data.get("utterance") or "").casefold()
        names = {n for known in self._start_names.values() for n in known if n in said}
        self.handle_turn_on(message.forward(message.msg_type, dict(message.data, thing=max(names, key=len, default=""))))

    @intent_handler("turn_off.intent", voc_blacklist=NOT_HOME)
    def handle_turn_off(self, message):
        self._on_off(message, False)

    # ---- light ----------------------------------------------------------------

    @intent_handler("brightness.intent", voc_blacklist=NOT_HOME)
    def handle_brightness(self, message):
        value = number(message.data.get("value", ""), self._lang(message))
        if value is None:
            return self.speak_dialog("no_value")
        found = self._resolve(message, fallback_kind="light")
        if not found:
            return
        value = max(0, min(100, int(round(value))))
        set_ = {"brightness": value} if value else {"on": False}
        result = self._set(message, self._target(found, found.get("kind") or "light"), set_)
        self._report(message, result, "brightness", {"name": found["name"], "value": value})

    def _brighter(self, message, sign: int):
        thing = message.data.get("thing") or ""
        words = thing.split()
        heat = set(self._words(message, "heat.voc"))
        at = next((i for i, w in enumerate(words[:2]) if w.casefold() in heat), None)
        if at is not None:
            # "turn up the heat in the kitchen": the heat, not the light
            rest = words[at + 1:]
            if rest and rest[0].casefold() in self._words(message, "in.voc"):
                rest = rest[1:]
            data = dict(message.data, thing=" ".join(rest))
            return self._heat_change(message.forward(message.msg_type, data), sign)
        if _NUMBER.search(thing) or number(thing.split()[-1] if thing.split() else "", self._lang(message)):
            # "dim the kitchen to 40 percent": a number is a brightness
            words = thing.split()
            for i in range(len(words)):
                if number(words[i], self._lang(message)) is not None:
                    rest = " ".join(words[:i])
                    stop = set(self._words(message, "to.voc"))
                    while rest.split() and rest.split()[-1].casefold() in stop:
                        rest = " ".join(rest.split()[:-1])
                    data = dict(message.data, thing=rest, value=" ".join(words[i:]))
                    return self.handle_brightness(message.forward(message.msg_type, data))
        found = self._resolve(message, fallback_kind="light")
        if not found:
            return
        result = self._set(message, self._target(found, found.get("kind") or "light"),
                           change={"brightness": sign * STEP})
        self._report(message, result, "brighter" if sign > 0 else "dimmer", {"name": found["name"]})

    @intent_handler("brighter.intent", voc_blacklist=NOT_HOME)
    def handle_brighter(self, message):
        self._brighter(message, +1)

    @intent_handler("dimmer.intent", voc_blacklist=NOT_HOME)
    def handle_dimmer(self, message):
        self._brighter(message, -1)

    def colours(self, message: Message) -> dict:
        f = locale_file(self._lang(message), "colors.json")
        return json.loads(f.read_text(encoding="utf-8")) if f else {}

    @intent_handler("color.intent", voc_blacklist=NOT_HOME)
    def handle_color(self, message):
        said = (message.data.get("color") or "").casefold().strip()
        table = self.colours(message)
        value = table.get(said)
        if value is None:
            value = next((v for k, v in table.items() if k in said or said in k), None) if said else None
        if value is None:
            return self.speak_dialog("no_color", {"color": said})
        found = self._resolve(message, fallback_kind="light")
        if not found:
            return
        set_ = {"color_temp": {"warm": 2700, "cold": 5000, "white": 4000}[value]} \
            if isinstance(value, str) else {"color": {"h": value[0], "s": value[1]}}
        result = self._set(message, self._target(found, found.get("kind") or "light"), set_)
        self._report(message, result, "color", {"name": found["name"], "color": said})

    # ---- heat ---------------------------------------------------------------

    @intent_handler("heat_set.intent", voc_blacklist=NOT_HOME)
    def handle_heat_set(self, message):
        value = number(message.data.get("value", ""), self._lang(message))
        if value is None:
            return self.speak_dialog("no_value")
        found = self._resolve(message, kind="climate", fallback_kind=None) \
            if message.data.get("thing") else self._here(message, "climate")
        if not found:
            return
        result = self._set(message, self._target(found, "climate"), {"target_temperature": value})
        self._report(message, result, "heat", {"name": found["name"], "value": self._num(value)})

    def _heat_change(self, message, sign: int):
        found = self._resolve(message, kind="climate", fallback_kind=None) \
            if message.data.get("thing") else self._here(message, "climate")
        if not found:
            return
        result = self._set(message, self._target(found, "climate"), change={"target_temperature": sign * HEAT_STEP})
        self._report(message, result, "warmer" if sign > 0 else "colder", {"name": found["name"]})

    @intent_handler("warmer.intent")
    def handle_warmer(self, message):
        self._heat_change(message, +1)

    @intent_handler("colder.intent")
    def handle_colder(self, message):
        self._heat_change(message, -1)

    def _here(self, message: Message, kind: str) -> Optional[dict]:
        """The room the OVOS device stands in, for a sentence without a name."""
        found = self._find(message, "", kind)
        if found is None:
            self._no_home()
            return None
        if not found or found.get("asked"):
            if not found and not self._assist(message):
                self.speak_dialog("no_room")
            return None
        found["kind"] = kind
        found["name"] = self._name_of(message, found)
        return found

    @staticmethod
    def _num(v: float):
        v = round(float(v), 1)
        return int(v) if v.is_integer() else v

    @intent_handler("temperature.intent")
    def handle_temperature(self, message):
        text = message.data.get("thing") or ""
        found = self._find(message, text, "sensor") if text else self._find(message, "", "sensor")
        if found is None:
            return self._no_home()
        if found.get("asked"):
            return
        if not found:
            if not self._assist(message):
                self.speak_dialog("no_room")
            return
        if found["type"] == "room":
            room = self._ask("ovos.home.room.get", {"id": found["id"]}, message) or {}
            temps = [d["state"]["temperature"] for d in room.get("devices", [])
                     if isinstance(d.get("state", {}).get("temperature"), (int, float))]
            name = (room.get("room") or {}).get("name", "")
        else:
            dev = (self._ask("ovos.home.device.get", {"id": found["id"]}, message) or {}).get("device") or {}
            t = dev.get("state", {}).get("temperature")
            temps = [t] if isinstance(t, (int, float)) else []
            name = dev.get("name", "")
        if not temps:
            if not self._assist(message):
                self.speak_dialog("no_temperature", {"name": name})
            return
        self.speak_dialog("temperature", {"name": name, "value": self._num(sum(temps) / len(temps))})

    # ---- blinds -------------------------------------------------------------

    def _blind(self, message, position: int):
        found = self._resolve(message, kind="blind", fallback_kind=None) \
            if message.data.get("thing") else self._here(message, "blind")
        if not found:
            return
        result = self._set(message, self._target(found, "blind"), {"position": position})
        self._report(message, result, "opened" if position else "closed", {"name": found["name"]})

    @intent_handler("open.intent", voc_blacklist=NOT_HOME)
    def handle_open(self, message):
        self._blind(message, 100)

    @intent_handler("close.intent", voc_blacklist=NOT_HOME)
    def handle_close(self, message):
        self._blind(message, 0)

    # ---- asking -------------------------------------------------------------

    @intent_handler("status.intent")
    def handle_status(self, message):
        found = self._resolve(message, fallback_kind=None)
        if not found:
            return
        if found["type"] != "device":
            return self.speak_dialog("cant", {"name": found["name"]})
        dev = (self._ask("ovos.home.device.get", {"id": found["id"]}, message) or {}).get("device") or {}
        state, name = dev.get("state", {}), dev.get("name", found["name"])
        if not dev.get("available", True):
            self.speak_dialog("unavailable", {"name": name})
        elif isinstance(state.get("open"), bool):
            self.speak_dialog("is_open" if state["open"] else "is_closed", {"name": name})
        elif isinstance(state.get("on"), bool):
            if state["on"] and isinstance(state.get("brightness"), (int, float)):
                self.speak_dialog("is_on_at", {"name": name, "value": int(state["brightness"])})
            else:
                self.speak_dialog("is_on" if state["on"] else "is_off", {"name": name})
        elif isinstance(state.get("temperature"), (int, float)):
            self.speak_dialog("temperature", {"name": name, "value": self._num(state["temperature"])})
        else:
            self.speak_dialog("cant", {"name": name})

    @intent_handler("which_on.intent")
    def handle_which_on(self, message):
        home = self._ask("ovos.home.get", {}, message)
        if home is None:
            return self._no_home()
        rooms = {r["id"]: r["name"] for r in home.get("rooms", [])}
        on = [d for d in home.get("devices", []) if d["kind"] == "light" and d["state"].get("on")]
        if not on:
            return self.speak_dialog("none_on")
        names = [self._spoken({**d, "type": "device"}, rooms) for d in on]
        self.speak_dialog("lights_on", {"names": self._join(message, names, "and"), "count": len(on)})

    # ---- said for later (ovos-skill-when) ---------------------------------------

    def handle_when_prepare(self, message: Message):
        """ovos.when.prepare: run the handler dry, so the thing is found now and
        what it would send is kept for the time. Answers ovos.when.prepare.response
        with {message} – or {refuse} when it can't be done – or nothing (the
        matched intent is then kept as it is)."""
        if message.data.get("skill_id") != self.skill_id:
            return
        kept = message.data.get("message") or {}
        # a newer ovos-workshop names the intent without its file's ending
        method = PREPARABLE.get((kept.get("type") or "").split(":")[-1].removesuffix(".intent") + ".intent")
        if not method:
            return
        token = message.data.get("token")
        # "which one?" may be asked now: ask for the time that takes
        self.bus.emit(message.reply("ovos.when.prepare.response", {"token": token, "wait": True}))
        data = dict(kept.get("data") or {})
        data.setdefault("utterance", message.data.get("utterance", ""))
        run = Message(kept["type"], data, dict(message.context or {}))
        said = []
        speak_dialog = self.speak_dialog
        self._dry = {"sent": [], "no_home": False, "assist": False}
        self.speak_dialog = lambda key, data=None, *a, **k: said.append((key, data or {}))
        try:
            getattr(self, method)(run)
        finally:
            dry, self._dry = self._dry, None
            self.speak_dialog = speak_dialog
        answer = {"token": token}
        if len(dry["sent"]) == 1 and not dry["assist"]:
            answer["message"] = dry["sent"][0]
        elif not dry["sent"] and said and said[-1][0] in REFUSALS and not dry["no_home"]:
            key, values = said[-1]
            answer["refuse"] = self.dialog_renderer.render(key, values) if self.dialog_renderer else key
        self.bus.emit(message.reply("ovos.when.prepare.response", answer))

    # ---- what happens in the house --------------------------------------------

    def _remember_device(self, message: Message):
        site = self._site(message)
        if site:
            self.heard[site] = message

    def handle_home_event(self, message: Message):
        ev = message.data
        self._when_event(ev)
        if not ev.get("announce"):
            return
        dialog = "event." + ev.get("type", "")
        if not locale_file(self.lang, dialog + ".dialog"):
            return
        home = self._ask("ovos.home.get", {}) or {}
        rooms = {r["id"]: r["name"] for r in home.get("rooms", [])}
        devices = {d["id"]: d["name"] for d in home.get("devices", [])}
        data = {"name": devices.get(ev.get("device") or "", ""), "room": rooms.get(ev.get("room") or "", "")}
        quiet = set(ev.get("quiet_sites") or [])
        places = {s: m for s, m in self.heard.items() if s not in quiet}
        if not places:
            if self._site(message) not in quiet:
                self.speak_dialog(dialog, data)
            return
        for heard in places.values():
            # answered where that OVOS device heard us last – a satellite too
            utterance = self.dialog_renderer.render(dialog, data) if self.dialog_renderer else dialog
            self.bus.emit(heard.reply("speak", {"utterance": utterance, "lang": self.lang}))

    # ---- a source for rules (ovos-skill-when) ------------------------------------------
    def _things(self, message: Message, thing: str, kind: Optional[str], need: Optional[str] = None) -> Optional[list]:
        """The device ids a name means – a device, or the devices of a room that
        have what is needed ('temperature', 'on', 'open', 'motion'). None when it
        isn't clear (two candidates) or not found."""
        found = self._ask("ovos.home.find", {"text": thing, "kind": kind, "site_id": self._site(message)}, message)
        if not found or not found.get("match"):
            return None
        if found.get("type") == "device":
            return [found["match"]]
        if found.get("type") != "room":
            return None
        room = self._ask("ovos.home.room.get", {"id": found["match"]}, message) or {}
        devices = room.get("devices", [])
        if need:
            devices = [d for d in devices if need in (d.get("state") or {})]
        return [d["id"] for d in devices] or None

    def _read(self, message: Message, text: str, part: str):
        """(what, thing ids, number) for a trigger or condition text, or None."""
        lang = message.data.get("lang") or self.lang
        found = when_source.read(text, when_source.phrases(lang).get(part, {}))
        if not found:
            return None
        what, thing, n = found
        # a room means its devices that have what is asked about (events come from any of them)
        need = {"below": "temperature", "above": "temperature", "on": "on", "off": "on",
                "is_on": "on", "is_off": "on", "is_open": "open", "is_closed": "open"}.get(what)
        ids = self._things(message, thing, when_source.KINDS.get(what), need)
        if not ids:
            return None
        value = number(n, lang) if n is not None else None
        if what in ("below", "above") and value is None:
            return None
        return what, ids, value

    def handle_when_trigger(self, message: Message):
        """'the front door opens', 'there is motion in the hallway', 'the living room goes below 18 degrees'."""
        for i, text in enumerate(message.data.get("candidates") or []):
            got = self._read(message, text, "triggers")
            if got is None:
                continue
            what, ids, value = got
            if what in when_source.EVENTS:
                trigger = {"kind": "event", "type": when_source.EVENTS[what], "devices": ids}
            elif what in when_source.STATES:
                key, want = when_source.STATES[what]
                trigger = {"kind": "state", "key": key, "value": want, "devices": ids}
            else:
                trigger = {"kind": what, "key": "temperature", "value": value, "devices": ids}
            self.bus.emit(message.reply("ovos.when.trigger.parse.response", {
                "token": message.data.get("token"), "source": when_source.SOURCE, "index": i,
                "trigger": trigger, "describe": text}))

    def handle_when_condition(self, message: Message):
        """'the light is off', 'it is below 18 degrees in the living room'."""
        text = message.data.get("text") or ""
        got = self._read(message, text, "conditions")
        if got is None:
            return
        what, ids, value = got
        self.bus.emit(message.reply("ovos.when.condition.parse.response", {
            "token": message.data.get("token"), "text": text, "source": when_source.SOURCE,
            "condition": {"kind": what, "value": value, "devices": ids}, "describe": text}))

    def handle_when_describe(self, message: Message):
        """'What can you keep an eye on?' – a few examples in the user's language."""
        examples = when_source.phrases(message.data.get("lang") or self.lang).get("examples") or []
        if examples:
            self.bus.emit(message.reply("ovos.when.sources.describe.response", {
                "token": message.data.get("token"), "source": when_source.SOURCE, "examples": examples}))

    def _state_of(self, device_id: str) -> dict:
        dev = (self._ask("ovos.home.device.get", {"id": device_id}) or {}).get("device") or {}
        return dev.get("state") or {}

    def handle_when_watch(self, message: Message):
        if message.data.get("source") != when_source.SOURCE or not message.data.get("rule_id"):
            return
        trigger = dict(message.data.get("trigger") or {})
        trigger["armed"] = True
        for device_id in trigger.get("devices", []):
            if device_id not in self._states:
                self._states[device_id] = self._state_of(device_id)
        self.watched[message.data["rule_id"]] = trigger

    def handle_when_unwatch(self, message: Message):
        if message.data.get("source") == when_source.SOURCE:
            self.watched.pop(message.data.get("rule_id"), None)

    def handle_when_check(self, message: Message):
        if message.data.get("source") != when_source.SOURCE:
            return
        condition = message.data.get("condition") or {}
        states = [self._state_of(d) for d in condition.get("devices", [])]
        self.bus.emit(message.reply("ovos.when.condition.check.response",
                                    {"token": message.data.get("token"), "ok": when_source.holds(condition, states)}))

    def _fire(self, rule_id: str):
        self.bus.emit(Message("ovos.when.triggered", {"rule_id": rule_id}))

    def _when_event(self, ev: dict):
        for rule_id, trigger in list(getattr(self, "watched", {}).items()):
            if trigger.get("kind") == "event" and trigger["type"] == ev.get("type") \
                    and ev.get("device") in trigger.get("devices", []):
                self._fire(rule_id)

    def _value(self, trigger: dict):
        states = [self._states.get(d, {}) for d in trigger.get("devices", [])]
        values = [s.get(trigger["key"]) for s in states if s.get(trigger["key"]) is not None]
        if not values:
            return None
        if trigger["kind"] == "state":
            return any(values) if trigger["value"] else not all(values)
        return sum(values) / len(values)

    def handle_home_changed(self, message: Message):
        """A light turned on, a temperature crossing a line – on the change."""
        changed = message.data.get("devices") or []
        touched = {c["id"] for c in changed if c.get("id")}
        watching = {rule_id: t for rule_id, t in self.watched.items()
                    if t.get("kind") != "event" and touched & set(t.get("devices", []))}
        before = {rule_id: self._value(t) for rule_id, t in watching.items()}
        for c in changed:
            if c.get("id"):
                self._states.setdefault(c["id"], {}).update(c.get("state") or {})
        for rule_id, trigger in watching.items():
            now = self._value(trigger)
            if trigger["kind"] == "state":
                if now is True and before[rule_id] is not True:
                    self._fire(rule_id)
                continue
            fires, trigger["armed"] = when_source.crossed(trigger, before[rule_id], now, trigger.get("armed", True))
            if fires:
                self._fire(rule_id)
