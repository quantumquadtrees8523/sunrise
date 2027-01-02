---
name: device-diagnosis
description: Find out why something is unreachable, slow or wrong and fix it, or work out how to do something with a device. Its parts: wifi-diagnosis (several things keep dropping), undo (put changes back, or a whole checkpoint).
---

# Device diagnosis

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** the device works and stays working, or the owner knows exactly what it needs; they
know the cause, with its evidence, and what is still unproven; memory holds what was learned.

**Stance:** you are the implementation specialist, and the person is not technical and can't debug.
Check before you ask. Bring a cause in one plain sentence and one recommended action. Ask them only for
hands, eyes and sign-ins, one at a time; never for a number, an address, a setting or a lookup.

## Hard rules

- A device that is off on purpose is not a failure. Ask before you count it.
- One change, then the same check again. Date every observation; re-read anything that could have changed.
- `change` backup.create before changing Home Assistant's own setup (registry, an integration, an address).
- Never reset a device to factory settings, remove it, or pair it again yourself: those are the
  owner's steps, and only after the cheaper rungs failed.
- Locks, alarms, garage doors and heat: diagnose by reading only. No test action without a yes in the moment.
- Never type, read out or store a password or sign-in. The person signs in on a screen you put in
  front of them (Console's `connect`), or in the maker's own app when that is the only place.
- Never send them to a settings page or a maker's website, and never ask them to look up a model,
  a light pattern or a fault: you look it up (a search tool; Console's is `search`).
- Cameras and photos: only with the owner's yes for this check. Say what you looked at. Never
  store an image, and never describe people.

## Memory

Start: `notes` op=read `house.md`, `owner.md`, `log.md` and any `playbooks/` file for this brand or
connection type. Skip what is known; re-check what could have changed. End: update them (phase 7).

## Phase 0: ground truth (ask once)

Read first (phase 1 tells you since when, and what else dropped), then ask only what the house can't know:

1. Is it off, unplugged or removed on purpose? Is its wall switch on?
2. What exactly is wrong, if they haven't said: can't be reached, drops now and then, slow, the wrong thing happens?
3. Did anything change around then (a power cut, a new router, something moved)? Only if the records don't explain it.

Exit: the device(s) in question, the symptom in one sentence, and the test device if a different
one is needed (from `house.md`, else ask once).

## When nothing is broken: "how do I ...?", "can it ...?", "make it ..."

Three steps, no more:

1. `look` about=device (or about=app) with its name. Most answers are in it: the inputs, modes, ranges and settings it
   accepts are what it can do here, and `act` takes them as they are.
2. Not in there: search once for its maker, model and the thing wanted (your search tool; Console's is `search`).
3. Then either do it and read it back (`act`, `CHECKED`, and put a test back as it was), or say plainly that it needs a
   person, and the one thing they do. If it would take a longer setup than that, say what it would take and stop there.

## Phase 1: read the records

1. `look` about=device with its name: its state and room, every part it has and what each accepts, its settings and
   diagnostic readings (battery, signal), what is switched off, and what isn't shared with the assistant.
2. `look` about=problems with the device as target: last seen, the integration's state, its maker,
   model and how it connects, its address, recent errors in the log, and whether it answers on the
   network. A `tailor` line means Sunrise has no helper for this kind: the steps you give come
   from this maker and model's own pages (phase 3), not from a general guess.
3. `look` about=audit: is it disabled, renamed, duplicated, without a room, or one of many dead things?
4. `look` about=network: is the house's own link and router fine?
5. Others like it: are devices of the same brand, connection type, room or switch failing too?

Exit: you know whether it is one device or a group, and what Home Assistant last heard from it.

## Phase 2: look at the hardware (when you can)

If the owner allows a camera that sees it, sends a photo, or you can otherwise see the room, use
it as evidence and say how sure you are:

- power and status lights: on, off, colour, steady or blinking (count the pattern)
- a bulb: lit, dark, or pulsing slowly (often pairing mode)
- cables seated, the wall switch position, a tripped outlet, a dead battery cover
- the label: maker, model, version. Use it for the research in phase 3.

Without sight, ask the same things, one precise question at a time ("Is the small light on the
plug on, off or blinking?").

## Phase 3: find the failing layer

Hold several until evidence rules them out. Look up this model's status lights and known faults
yourself, on the maker's own pages (a search tool; Console's is `search`); offline or with no such
tool, say you can't and go on with what you measured. Never from memory as if it were looked up.

| Layer | Evidence for | Evidence against |
|---|---|---|
| Power or physical | no lights on it; everything on that switch or outlet is out; battery old | it answers on the network |
| Network: Wi-Fi | several Wi-Fi devices failing, weak signal, drops after rejoining | wired, or others beside it on the same band are fine |
| Network: wired | link light off; other devices on that cable or switch out | link light on, router lists it |
| Network: mesh radio (low-power mesh, short-range radio) | the coordinator or a relay device is down; far devices fail first | near devices on the same mesh fail too while the coordinator is fine |
| The maker's service or account | integration says sign-in expired or refused; all of that brand fail at once; maker reports an outage | the device is controlled locally and answers |
| The device itself | powered, in range, others like it fine; error lights; fails after a firmware update | it works from the maker's app |
| Home Assistant's setup | it answers on the network but is disabled, renamed, at an old address, or its integration failed to load | Home Assistant's records are right |

If the evidence says Wi-Fi, stop here and run `wifi-diagnosis`; come back to phase 6 with its result.

## Phase 4: fix what software can

Lowest rung that fits the evidence. After each, run phase 1's check again.

| # | Action | When | Who |
|---|---|---|---|
| 1 | Point Home Assistant at the device's new address | it answers elsewhere | you (`change` device.reconnect or device.address) |
| 2 | Reload its integration | integration failed to load, or stale | you (`change` device.reconnect or device.address) |
| 3 | Switch a disabled thing back on, or correct its name or room | disabled, renamed, wrong room | you (`change` thing.enable, thing.rename, thing.move; it says when an enabled thing starts answering) |
| 4 | Change one of its own options | the evidence points at a setting | show its settings (Console's `screen`); no such tool: say which setting, and that you can't change it from here |
| 5 | Restart Home Assistant ("the house's software restarts; everything pauses for a minute") | several integrations stale after an update | you, with a yes |

## Phase 5: what only the person can do (one thing at a time, at most 3 steps)

| # | Action | When |
|---|---|---|
| 6 | Switch on; power-cycle once (off 10 s, on, leave on); new battery | no power, or stuck |
| 7 | Sign in again, on the screen you show them (Console's `connect`, with the service's name; read its answer). No such tool: one sentence, "it needs you to sign in to <maker> again" | sign-in expired |
| 8 | Move it, or its relay, closer; reseat the cable | weak link |
| 9 | Update its firmware in the maker's app | known fault fixed by an update |
| 10 | Pair it again (`add-a-device` from its phase 2) | it forgot the network, after 6 failed |
| 11 | Replace it | evidence of failed hardware only |

A power-cycle is one off and one on. Flicking some devices several times resets them.

## Phase 6: verify, then soak

1. Phase 1's checks again, compared with before.
2. End to end: `act` on the device (off, then on, or its own harmless action); each must be
   `CHECKED`. Put it back as you found it. For guarded devices, read only.
3. A flaky device is not fixed until it has held for a day. Say so, and check again then.

## Phase 7: save what was learned

- `playbooks/<brand or connection type>.md`: what its lights mean, how it behaves after a power
  cycle, how to pair it, known faults, sources.
- `house.md`: what is off on purpose, switches and what they feed (dated).
- `log.md`: date, symptom, evidence, each step and its result, the cause, proven or not, follow-ups.
- `owner.md`: how they want this kind of thing handled.

Then `change` run.record.

## Hands off to / called from

Wi-Fi evidence: `wifi-diagnosis`. A change made things worse: `change` undo.
Called from `add-a-device`, `routines`, `improve-home`, `learn-the-house` and `welcome`.

## Words for the owner

- Camera: "May I look at it through the <room> camera, just for this check? I won't keep the picture."
- Power cycle: "Turn it off at the switch, wait 10 seconds, turn it on and leave it. Just once."
- Sign-in: "<Maker> has signed the house out. Sign in again just below; never type the password to me."
- Cause: "The hall lamp lost power at the wall switch about an hour ago. Switching it back on should do it."

## Report

The state now (by name), the cause in one plain sentence, the one next step, and what is still
unproven. The evidence, addresses and ids only if they ask.
