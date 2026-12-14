"""The home as a source for rules said to ovos-skill-when.

    "when the front door opens and it's after 6 pm, turn on the light in the hallway"
    "when there is motion in the hallway, …"
    "when the temperature in the living room goes below 18 degrees, …"
    "… and the light is off"

ovos-skill-when knows no devices; this reads its part of the sentence, finds
the thing with ``ovos.home.find`` and watches it:

* events from ``ovos.home.event`` – a door opening or closing, motion, a
  button pressed;
* changes in ``ovos.home.changed`` – a light turned on or off, a temperature
  going below or above a number (on the crossing, with a little hysteresis,
  not every minute while it stays there).

Conditions ("the light is off", "it is below 18 degrees in the living room")
are checked with ``ovos.home.device.get`` when the rule fires. The words are
each language's ``when_source.json``: ``{thing}`` is a device or a room,
``{n}`` a number.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

SOURCE = "home"
LOCALE = Path(__file__).resolve().parent / "locale"
#: a temperature that crossed a line must come this far back before it counts again
HYSTERESIS = 0.5
#: what each trigger watches
EVENTS = {"opens": "contact.opened", "closes": "contact.closed", "motion": "motion.detected",
          "pressed": "button.pressed"}
STATES = {"on": ("on", True), "off": ("on", False)}
#: the kind of thing to look for, per trigger or condition
KINDS = {"opens": "sensor", "closes": "sensor", "motion": "sensor", "pressed": "button",
         "on": None, "off": None, "below": "sensor", "above": "sensor",
         "is_on": None, "is_off": None, "is_open": "sensor", "is_closed": "sensor"}


def phrases(lang: str) -> dict:
    code = (lang or "en-US").split("-")[0].lower()
    names = [lang] + sorted(p.name for p in LOCALE.iterdir() if p.name.split("-")[0].lower() == code) + ["en-US"]
    for name in names:
        f = LOCALE / name / "when_source.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    return {}


def _pattern(line: str) -> re.Pattern:
    parts = []
    for w in line.lower().split():
        if w == "{thing}":
            parts.append(r"(?P<thing>.+?)")
        elif w == "{n}":
            parts.append(r"(?P<n>-?\d+(?:[.,]\d+)?|\w+)")
        else:
            parts.append(re.escape(w))
    return re.compile(r"^\s*" + r"\s+".join(parts) + r"\s*$")


def read(text: str, templates: dict) -> Optional[tuple[str, str, Optional[str]]]:
    """(what, thing, n) for the template that fits all of `text` – the longest first."""
    t = " ".join((text or "").lower().replace(",", " ").split())
    pairs = sorted(((what, line) for what, lines in templates.items() for line in lines),
                   key=lambda p: -len(p[1].split()))
    for what, line in pairs:
        m = _pattern(line).match(t)
        if m:
            return what, m.group("thing").strip(), m.groupdict().get("n")
    return None


def crossed(trigger: dict, before: Optional[float], now: Optional[float], armed: bool) -> tuple[bool, bool]:
    """(fires, armed) for a below/above trigger as a value goes from `before` to `now`."""
    if now is None:
        return False, armed
    line = trigger["value"]
    if trigger["kind"] == "below":
        if armed and now < line and (before is None or before >= line):
            return True, False
        return False, armed or now >= line + HYSTERESIS
    if armed and now > line and (before is None or before <= line):
        return True, False
    return False, armed or now <= line - HYSTERESIS


def holds(condition: dict, states: list[dict]) -> bool:
    """Does a condition hold for the states of its devices right now?"""
    kind = condition["kind"]
    if kind in ("is_on", "is_off"):
        on = [s.get("on") for s in states if isinstance(s.get("on"), bool)]
        return bool(on) and (any(on) if kind == "is_on" else not any(on))
    if kind in ("is_open", "is_closed"):
        opened = [s.get("open") for s in states if isinstance(s.get("open"), bool)]
        return bool(opened) and (any(opened) if kind == "is_open" else not any(opened))
    temps = [s["temperature"] for s in states if isinstance(s.get("temperature"), (int, float))]
    if not temps:
        return False
    avg = sum(temps) / len(temps)
    return avg < condition["value"] if kind == "below" else avg > condition["value"]
