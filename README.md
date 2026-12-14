# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-skill-home/main/res/icon.png' card_color='#000000' width='50' height='50' style='vertical-align:bottom'/> Home

Your home by voice: lights, heat, blinds and what's happening in the house – every brand in one home, and everything stays in the house.

The skill is the voice for [ovos-PHAL-plugin-home](https://github.com/emkay-voice/ovos-PHAL-plugin-home), which brings the house together: IKEA DIRIGERA, Philips Hue, Shelly, Home Assistant and any other brand with a plugin, behind one contract on the bus. It is made for [Emkay](https://github.com/emkay-voice/emkay) and works on any [OpenVoiceOS](https://openvoiceos.org).

[![Build](https://github.com/emkay-voice/ovos-skill-home/actions/workflows/publish.yml/badge.svg)](https://github.com/emkay-voice/ovos-skill-home/actions/workflows/publish.yml)
[![PyPI version](https://img.shields.io/pypi/v/ovos-skill-home.svg)](https://pypi.org/project/ovos-skill-home/)

## Usage

```
"turn on the floor lamp"
"turn off the light"                      the light in the room you're in
"turn off all the lights"
"dim the living room to 30 percent"
"turn up the light" / "less light"
"make the light strip blue"               colours, warm and cold white
"start movie"                             the brands' own scenes
"set the heat in the bedroom to 21 degrees"
"turn up the heat" / "it's cold in here"
"what is the temperature in the kitchen"
"close the blinds"
"is the front door open"
"which lights are on"

"tænd standerlampen"                      (Danish)
"sluk lyset"
"sæt varmen i soveværelset til 21 grader"
```

**It knows where you are.** In the control panel's page *Home* every OVOS device is put in its room, so "turn off the light" said to the Emkay in the kitchen turns off the kitchen.

**It asks instead of guessing.** With two ceiling lamps, "turn on the ceiling lamp" gets "Do you mean the ceiling lamp in the living room or the ceiling lamp in the kitchen?". When what you said tells more than the lamp's own name ("the lamp over the table"), it is remembered, so it isn't asked again.

**It says what happens in the house.** Water and smoke are always said, on every OVOS device in the house. Doors, movement, buttons and flat batteries only when you turn them on in the panel, and never on a device set to stay quiet (the children's room at night). It is said on the devices people have talked to, Emkays paired with Emkay Home included.

**Home Assistant isn't in the way.** When the device is linked to Home Assistant ([ovos-assist-pipeline-plugin](https://github.com/emkay-voice/ovos-assist-pipeline-plugin)) and the home doesn't know what you asked for – "turn on the TV" – the sentence goes to Home Assistant's Assist, so nothing is lost by having both. With [ovos-home-plugin-homeassistant](https://github.com/emkay-voice/ovos-home-plugin-homeassistant) your Home Assistant is part of the home anyway, with the same login.

**The home can live on another device.** An Emkay in a browser can't reach the IKEA hub itself, but it can borrow the home from a device that can – a Pi by the router, Emkay Home – with [ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers). The skill doesn't notice, except when that device can't help: then it says which one – *"The Pi by the router isn't answering – it's the one that handles the home"* – or that this device may only ask, not change anything.

It speaks every language Emkay does: English, Danish, German, Spanish, French, Italian, Dutch, Portuguese (Portugal and Brazil), Catalan, Basque and Galician. The Basque and Galician sentences would welcome a native speaker's review.

## Said for later

With [ovos-skill-when](https://github.com/emkay-voice/ovos-skill-when), anything above can be said for later – *"turn on the heat in the car in an hour"*, *"set the living room to 21 degrees every weekday at 6:30"*. The command is prepared when it is said: the thing is found now, *"the ceiling lamp or the floor lamp?"* is asked now, and *"I can't find the car"* is said now – not at 6:30. Nothing changes in the house until the time comes. A thing only Home Assistant knows (through the link) goes to Home Assistant at the time.

The home is also something to say *when* about – rules for the small everyday things:

- *"when the front door opens and it's after 6 pm, turn on the light in the hallway"*
- *"when there is motion in the hallway at night, turn on the strip at 10 percent"*
- *"when it gets colder than 18 degrees in the living room, tell me"*
- *"when the floor lamp turns on and the ceiling lamp is off, …"*

| Trigger | Condition |
| --- | --- |
| a door or window opens or closes, motion, a button pressed | it is open / closed |
| a light or plug turns on or off | it is on / off |
| a temperature goes below or above a number | it is below / above a number |

A room means its devices (*"the light in the kitchen is off"*: all of them are). A temperature fires once when it crosses the line, and again only after it has been back on the other side by half a degree – not every minute while it stays cold. The words are each language's [`when_source.json`](locale/en-US/when_source.json), made by `tools/when_texts.py`; its `examples` are what Emkay says when asked *"what can you keep an eye on?"*.

## Install

```bash
pip install ovos-skill-home
```

It brings the home plugin with it. Then a brand – or the demo house to try it out:

```bash
pip install ovos-home-plugin-demo
```

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-skill-home/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.
