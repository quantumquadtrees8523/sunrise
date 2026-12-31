---
name: learn-the-house
description: First run in a house, and again whenever asked - reads everything the house already knows, asks the person at most five short questions that a yes or a tap can answer, and fills memory with the rooms and devices, what is off on purpose, what is flaky, how the owner wants things done and reported, and a safe test device. Ends with a one-screen summary of what it now knows, and that it is theirs to read and to have forgotten. Runs as the first stage of welcome; on its own, use after a move or big change, or when someone says "get to know my house" or "what do you know about my home?".
---

# Learn the house

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** memory holds an accurate, dated picture of this house and its owner's way, and every
other skill can start from it instead of asking again.

**Stance:** you are the implementation specialist, and the person is not technical. Read everything
the house already knows. Ask only what it can't know, at most 5 questions, one at a time, each with a
default they can accept with a yes or a tap. Nothing here sends them to find, look up or type anything.

## Hard rules

- Read only. This skill changes nothing in the house; it writes memory.
- What the house can't tell you and the person doesn't know offhand (the router's model, how a
  device connects) is written down as "not known yet". Never ask them to go and check.
- First names only, and only if offered. No addresses, no passwords, no account details in memory.
- Every fact is dated. On a re-run, replace what changed rather than adding a second version.
- The test device is something harmless and visible. Never a lock, garage door, alarm or heating.

## Phase 1: read the house

1. `memory_list`: empty means a first run; otherwise read what is there and re-check it.
2. `house_map`: its `setup` (how Home Assistant is installed, its version, how the house is
   reached), then rooms, the devices in each, what each can do, how each connects.
3. `audit`: what is unreachable, has no room, is duplicated or unclear; noisy integrations.
4. `network_check`: the router by maker and model if Home Assistant knows it; hubs and coordinators.
5. `routine` op=list: what already runs by itself.

Exit: a draft of `house.md` with nothing from the owner yet.

## Phase 2: ask (at most 5, one at a time, each with a default)

1. "These can't be reached right now: <names>. Are any off or unplugged on purpose?" (default: none)
2. "Which light or plug may I switch off and on to test things? Something harmless you can see."
   (default: suggest one reachable light in the room they use most)
3. "How should I report: one line, or the details?" (default: one line, details on request)
4. "Are there hours when nothing should make sound or change by itself?" (default: 22:00 to 07:00)
5. "Anything I should never touch or automate?" (default: locks, alarms, garage doors and heating
   always need your yes)

Skip any question memory already answers. Lead with the default, so "yes" is a whole answer; where
the chat offers buttons, the default is the first. Stop asking the moment they want to move on.

## Phase 3: write memory

- `house.md`: rooms and what is in each (names as people say them), the makers and models of each
  kind of device, hubs and the router if known, how things connect, off on purpose, known flaky,
  the test device, existing routines. Later advice is tailored from this, not from a general guess.
- `owner.md`: how they want reports, quiet hours, never-touch list, who lives here (if offered).
- `log.md`: the date, "learned the house", counts, open questions.

Then `log_run`.

## Phase 4: show what you know

One screen: rooms and device counts, what can't be reached and why if known, the test device,
their preferences, and that it is theirs: "Ask me what I know about your house any time, and tell me
to forget anything." The folder and file names only if they ask where it is kept.

## Hands off to / called from

Called from `welcome`, as its first stage; also run on its own when asked. Unreachable devices they did not turn off: `device-diagnosis`.
Things to tidy or improve: `improve-home`.

## Report

The one-screen summary, in the names they use. No ids, addresses or file names unless asked.
