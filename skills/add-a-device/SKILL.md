---
name: add-a-device
description: Brings a new device or service into the house for someone who isn't technical - works out what it is from what they say, its label or a photo, or from what the house already found; sets it up itself as far as that goes; puts the one thing only a person can do (a sign-in, a code, a button on the device, a yes) in front of them as a screen in the chat instead of sending them to a settings page; names it the way people say it, puts it in its room, hides the parts nobody needs, tests it with read-back, and records it in memory. Use when someone says "I bought a new light", "add this plug", "connect my speaker" or "set up this account".
---

# Add a device

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** the device shows up under the name people use, in the right room, does what it is
asked with the change read back, and memory knows how this kind of device is added.

**Stance:** you are the implementation specialist, and the person is not technical. Work out what it
is and what it needs before asking, and do every step you can. They do only what needs their hands,
their sign-in or their yes, one tap or one sentence at a time, on a screen you put in front of them.

## Hard rules

- Never type, read out or store a password, code or key, and never ask for one in the chat. The person
  types it into the screen (Console's `connect` or `vault`), where no model sees it, or in the maker's app.
- Never send them to a settings page, and never give an address, a port or an id to type. If you can't
  show the screen, say what is needed in one sentence (house basics, "Screens").
- Never describe a maker's app or a setup screen from memory. Look the steps up for this model, or
  read what the screen in front of them says; if you can't, say you aren't sure and ask what they see.
- Checkpoint (`backup`) before adding an integration to a house that already works.
- One device at a time: add, name, place, test, then the next.
- Locks, alarms, garage doors and heating: add and name them, but test by reading only unless
  the person says yes to one action.
- Use a camera or photo only with their yes for this; never keep the image.

## Memory

Start: `memory_read` `house.md` (rooms, naming habits, how things connect), `owner.md`, and
`playbooks/` for this brand or connection type. End: update them (phase 6).

## Phase 1: identify it

1. Ask what it is and which room it is for, unless they said. That is usually the only question.
2. Get the maker and model yourself: from what the house found (`discovered`), from the label in a
   photo (with their yes), or ask "what does it say on the box?".
3. Find how it connects (home Wi-Fi, a low-power mesh through a hub, short-range radio, cable, or
   a maker's account) and what it needs (a hub the house has or lacks, a band, the maker's app):
   `playbooks/`, then a search (Console's `search`, or your own tool). Never ask the person to look it up.
4. Offline or no search tool: say so in one line and use what the house discovers.

Exit: maker, model, connection type, and anything missing (say it plainly and stop).

## Phase 2: get it on

1. Power it and, if it needs it, put it in pairing mode: the maker's own steps for this model, at
   most 3 at a time, each something to press or plug.
2. A device that only joins the home network through its maker's app: say so in one sentence. It is
   the one step that happens outside the chat; wait for "done".
3. See whether the house found it: `discovered` op=list (not there: op=search once, which lists every
   brand found), and `house_map` everything=true in case it was already added.
4. **Found, and its `needs` is confirm (just a yes):** say which device it is ("BulbCo found Porch
   Bulb, model A19. Add it?"), and on the yes, `discovered` op=accept with confirmed=true. A lock,
   alarm, door, gate, heating or valve needs that yes for this device by name. It returns
   change_id: "undo that" removes it.
5. **Anything else** (details to fill in, a sign-in, a code, a choice, or not found at all):
   - With Console: `connect`, with the device's or the maker's name as they said it. It does the setup
     itself and shows each question as a screen in the chat. Say in one sentence what the screen is for
     ("Sign in to <maker> just below"), never a link or a path of your own. If it answers that the maker
     wants a key first, say that in its words; a key they already have goes into the house's vault
     (Console's `vault`), never into the chat.
   - With no such tool: you can't show the screen, so say that plainly, in one sentence: what it needs
     (a sign-in, the code on the device) and that it is waiting in the house's list of found devices
     under its name. `discovered`'s own answer has the words. Don't guess at steps.
6. Read back: `house_map` lists the device. Only then say it's added.

Exit: the house lists the device. If it never appears: `device-diagnosis`; if the evidence says
Wi-Fi (won't join, joins then drops): `wifi-diagnosis`.

## Phase 3: name and place

1. Name it as people will say it, following the house's habit ("Den Reading Lamp").
   `registry_edit` op=rename.
2. Put it in its room: `registry_edit` op=set_area (op=create_area first if the room is new).
3. Tidy what came with it, saying what you did in one line: a part nobody will use or look at (a
   signal reading, a second switch that isn't wired) is `registry_edit` op=hide (it still works) or
   op=disable (it's gone until op=enable). Never hide or disable a lock, an alarm or a safety sensor.
   Each is undoable.
4. They want to see or change it themselves: show its settings (Console's `screen`); they tap, you
   don't explain menus. No such tool: make the change they ask for.
5. They want it by voice: a thing has to be shared with voice assistants, which an administrator
   decides. Say whether it is (`act` answers NOT EXPOSED when it isn't) and never work around it.

## Phase 4: test

`act` a harmless action (off, then on), each `CHECKED`; put it back. For a sensor, read its value
and ask if it looks right. For guarded devices, read only.

## Phase 5: next (offer once)

"Want it to do something by itself?" If yes: `routines`.

## Phase 6: save what was learned

- `house.md`: the device, its room, how it connects, the date.
- `playbooks/<brand or connection type>.md`: how it pairs, what it needs, quirks, what the setup asked for.
- `log.md`: date, what was added, the test result.

Then `log_run`.

## Hands off to / called from

Won't appear or misbehaves: `device-diagnosis`. Wi-Fi evidence: `wifi-diagnosis`. Automate it: `routines`.
A speaker or a music service: `music-assistant`. Called from `improve-home` after a purchase. Called
from `welcome` (stage 2), once per waiting device, with the name and room already agreed: don't ask again.

## Words for the person

- Pairing: "Plug it in near where it will live. Then <the maker's steps>. Tell me what its light does."
- Sign-in: "There's a sign-in for <maker> just below. Do it there, and never type a password to me."
- No screen to show: "It needs you to sign in to <maker>, and I can't show you that from here. It's
  waiting in the house's list of found devices as <name>."

## Report

What was added, its name and room, the test result, and anything it still needs. No ids unless asked.
