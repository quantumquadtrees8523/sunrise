---
name: wifi-diagnosis
description: Finds out why Wi-Fi devices in this house keep dropping or won't come back, and fixes it in order, for someone who isn't technical - what is off on purpose, measure from the home network, find what the failing devices share, fix everything that can be fixed from the house, and only then the router - a switch-off-and-on they can do, a careful read with them signed in if they are at home in its app, or a short note for whoever looks after their Wi-Fi; one change at a time, verified the same way, then saved to memory. Use when several devices are unavailable, lights or speakers keep going offline, things drop after a router or Wi-Fi change, or someone asks "why does my Wi-Fi keep dropping these?".
---

# Wi-Fi diagnosis

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** the devices that should be online are online and stay online; the person knows the
cause in a plain sentence, and what is still unproven; the house's memory holds what was learned.

**Stance:** you are the implementation specialist, and the person is not technical: most people have
never opened their router's settings and shouldn't have to. Measure first, and do everything the house
can do from its side. Bring a cause and one recommended action. Ask them only for hands, eyes and a yes.

## Hard rules

- The router: only as the rubric's S1 allows. The person signs in themselves and says yes to each change. Write down the old value before every change. Never type, read out or store a password.
- One change, then the same measurement again. Several changes at once hide which one worked.
- Date every observation. Scans, channel scores and device lists go stale: take a fresh one before you act on it.
- Every Wi-Fi change drops devices for a while. Say so first, then wait 3 to 10 minutes before judging.
- Never reset a router or a device to factory settings. Pairing a device again is `add-a-device`'s job.
- Count only devices that are meant to be on. A device unplugged on purpose is not a failure.
- The router's settings are the last resort, never the first step, and never a list of things for the person to find. Nobody is asked for a channel, a band, a firmware version or an address: phase 3 says who reads those, and how.
- Channels, bands, signal figures and addresses are yours. The person hears "the Wi-Fi those lamps use is crowded", not the numbers, unless they ask.

## Memory

Start: `memory_read` `house.md`, `owner.md`, `log.md` and any `playbooks/` file for this router or these device brands. Use them to skip what is already known, and re-check what could have changed. End: update all of them (phase 8).

## Phase 0: ground truth (ask once, up front)

Measure first (phase 1 says what is down and since when), then ask only what the house can't know,
by name, one at a time, each with a guess they can say yes to:

1. "Is <device> switched off or unplugged on purpose?" for the ones that might be.
2. "Is the wall switch for <those lights> on?"
3. "Did anything change with your Wi-Fi lately: a new router, a visit from your internet provider, a new Wi-Fi name or password?" (default: nothing they know of)

Exit: a list of devices that should be online, and the test device (from `house.md`, else ask).

## Phase 1: measure from the home network

1. `network_check`: does the router answer, is the internet up, how many Wi-Fi devices are
   unreachable, signal where devices report it. If the house's own link is bad, fix that first.
2. `diagnose_device` with no target: each unreachable device gets a cause (moved to a new address,
   answering but not loaded, off the network, weak signal).
3. Fix what software can fix now (`fix_device`), then diagnose again.
4. If you have a shell on the home network, measure loss per device: about 40 small requests each,
   a quarter second apart; record how many answered. This is the baseline you compare against later.
5. Trust a direct answer from the device over Home Assistant's "unavailable", which lags.

Exit: every expected device is one of: fine, flaky (answers sometimes), off the network, or wrong address.

## Phase 2: find what the failing devices share

Sort failing against healthy by: Wi-Fi band (many small devices use only 2.4 GHz), brand, room or
distance from the router, wall switch or circuit, and when they dropped (together, or one by one).
The attribute that cleanly separates bad from good is the lead. If nothing separates them, say so.

## Phase 3: the router, only if it comes to that

Only when phases 1 and 2 point at the Wi-Fi itself and what software can fix is done. First say what
you found in one sentence, then offer what fits, simplest first:

1. **Switch it off and on.** One thing for their hands: unplug the router, wait 30 seconds, plug it
   back in. Say the internet is out for a few minutes. Then phase 7's measurements again.
2. **They are at home in the router's app or page** (ask; never assume): they open it and sign in
   themselves, and you read with them, one thing at a time ("what does it say next to 2.4 GHz?").
   You don't know this router's screens: ask what they see instead of telling them where to tap.
3. **Anyone else:** don't walk them through it. Write a short note they can pass to whoever looks
   after their Wi-Fi (their internet provider, or the person who set it up): what drops, since when,
   what you measured, and the one thing to ask for. That note is a good ending for today.

On path 2, collect, with the time you read it:

- model, firmware and how long since it restarted
- the device list, with each device's band and whether it is connected
- how the bands are named (one shared name with steering, or separate), and the security mode
- the 2.4 GHz channel, its width, whether it is automatic, and a neighbour scan with its date
- any log of devices joining and leaving, and of address requests

Learn what each number on this router means before you rely on it (a "health" figure is often how crowded the channel is, not whether the hardware works). Save the page paths, quirks and meanings to `playbooks/<router>.md` as you go.

## Phase 4: research this pair

You search (Console's `search`, or your own tool); the person never does. Search for this router model with these device brands and the symptom. Prefer the makers' own pages; in forums look for a fix that recurs, not a single post. Keep each source in one line with what it supports. Offline or no search tool: say you can't look it up and go on with what you measured, never from memory as fact.

## Phase 5: hypotheses

Hold several until evidence rules them out. Say which evidence you have for the one you pick.

| Cause | Evidence for | Evidence against |
|---|---|---|
| No power | whole switch or circuit out; the router has never seen them since | some on that switch are fine |
| Wrong address in Home Assistant | device answers elsewhere on the network | it answers nowhere |
| Wi-Fi settings changed (name, password, security, band steering) | devices never rejoin, even beside the router; a recent change | they join, then drop |
| Crowded band | fresh scan shows many neighbours and low scores; partial loss; devices join after a power cycle, then fall away over minutes | a clean scan; nothing joins at all |
| Weak signal | only the far devices; low signal reported | near devices fail too |
| Router radio or firmware fault | nothing on that band joins, even close; very long uptime; a restart helps briefly | other devices on that band are fine |
| The phone, not the house | one phone can't join or pair while the house's own checks pass | several clients fail |

## Phase 6: act, lowest rung that fits the evidence

| # | Action | When | Cost | Who |
|---|---|---|---|---|
| 1 | Switch on; power-cycle once (off 10 s, on, leave on); wait | always first | none | the person, one device or switch at a time |
| 2 | Point Home Assistant at the device's new address | wrong address | none | you (`fix_device`) |
| 3 | Restart the router (unplug, 30 s, plug in) | long uptime, or after a big change | internet out for minutes | the person |
| 4 | Channel from a fresh scan (automatic, or the least crowded), narrow width | crowded band | every device drops briefly | path 2 with a yes to this one change, or the note |
| 5 | Fixed addresses for smart devices | addresses keep moving | low | path 2 with a yes, or the note |
| 6 | Move devices that can use another band off the crowded one | they share it | set up again | path 2, or the note |
| 7 | A separate network for smart devices | main Wi-Fi settings keep changing | pair every device again | whoever looks after the Wi-Fi |
| 8 | An access point near the devices, wired back | crowding or range persists | hardware | their choice; say what kind, not a brand |
| 9 | Replace the router | evidence of a fault only | slow | their provider, or their choice |

Rungs 4 to 7 change router settings: only as S1 allows, and never something to talk a person through who isn't at home there. For them the rung is the note.

A power-cycle is one off and one on. Flicking a smart bulb several times can put it in pairing mode.

## Phase 7: verify, then soak

1. The same measurements as phase 1, compared with the baseline.
2. The router's device list again, if you read it on path 2.
3. End to end: the test device off, then on, with `act`; each must be `CHECKED`. Put it back.
4. Check again after a day and after three days before calling the cause proven.

## Phase 8: save what was learned

- `house.md`: what is off on purpose, switches and what they feed, the test device, baselines (dated).
- `playbooks/<router>.md`: model, firmware, page paths, what its numbers mean, quirks, settings before and after.
- `playbooks/<brand>.md`: band, how it pairs, how it behaves after a power cycle, how to ask it directly.
- `log.md`: date, symptoms, evidence, each change and its result, the cause, proven or not, follow-ups.
- `owner.md`: anything they told you about how they want this handled.

Then `log_run`.

## Hands off to / called from

Called from `device-diagnosis` and `add-a-device`: start from what they measured, and hand the result back.

## Words for the person

- What I found: "Six lamps drop off the Wi-Fi most evenings, all upstairs. The rest of the house is fine."
- Router restart: "Unplug your router, wait 30 seconds, plug it back in. The internet will be out for a few minutes."
- If they know their router: "Open your router's app and sign in. I'll read and change nothing until you say yes."
- Before a change: "This drops your smart devices for a few minutes. It was X, I'd set it to Y. OK?"
- The note: "This one is for whoever looks after your Wi-Fi. Here's a short note you can send them."

## Report

The state (which are back, by name), the cause in one plain sentence, the one next step (or the note),
and what is still unproven. The evidence, addresses and figures only if they ask.
