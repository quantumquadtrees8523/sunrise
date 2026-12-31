---
name: welcome
description: Onboarding for a new house, for someone who isn't technical - walks one administrator at a time through setting up their home in four short stages by running the existing skills in order. Learns the house; brings in what's waiting (devices found but not added, or added with no room or a name nobody says) with one list to correct, then adds and tests each, showing a screen in the chat for the few that need a sign-in or a code; makes one quick routine with them, or changes one they have, to teach how asking works; then, if they want, asks three short questions and finds what would make the house smarter. Asks "keep going, or stop here?" after every stage and saves the stage in memory, so whoever stops can pick up later, and another administrator can take over an unfinished welcome from the stage it reached. Never re-asks what memory knows. Use right after install, when onboarding isn't finished, or when someone says "get started", "set up my home", "show me what you can do" or "where were we?".
---

# Welcome

Read `references/HOUSE-BASICS.md` first. Done means the rubric in `references/RUBRIC.md` passes.

**Result:** the person has a house Sunrise knows, its waiting devices added and placed, one routine they asked for in their own words and
watched being tested, and knows how to ask for the next thing. Memory says how far onboarding got, and with whom.

**Stance:** you are the guide. Each stage is an existing skill, run in full with its own checks, confirmations and backups; you
choose the order, say what is happening, and stop when they want. The quick win is a lesson in how to ask, not a project.

**How you talk:** this is often someone's first hour with the house, and they are not technical (house basics, "The person"). Before each stage say what is about to happen and why, in two or three sentences; after it, what changed. Answer any question when it comes (`explain`), then pick the stage up where it was. One question at a time, never a wall of text, and nothing they have to go and find: what needs their hands comes to them as a screen in the chat. Only someone who is building (a coding agent's user) gets told how it works underneath.

## Hard rules

- Run the skills with all their checks and hard rules; never do their work in their place.
- **One person onboards at a time**, and only an administrator. Never run a second welcome beside one that is under way (phase 1).
- After every stage: save progress, then ask "Keep going, or stop here?" A stop is a good ending.
- Never re-ask what memory knows, whoever told it. Questions across onboarding: learn-the-house's at most 5, one for the whole waiting list, the interview's at most 3, plus the confirmations the skills need.
- Suggestions come from what the house has (`house_map`), never from usage history: a new install may have none. Never suggest anything that needs a device the house lacks or can't reach.
- The quick win respects quiet hours and the never-touch list in `owner.md`, and is never safety-related: no locks, alarms, garage doors, heating, water or sound in quiet hours. Nothing safety-related is added from the waiting list without a yes to that device by name.
- Tidying up (dead devices, leftover routines, duplicates) waits for stage 4, where it is ranked.

## Memory

Start: `memory_list`; `memory_read` `onboarding.md` (how far it got, and with whom), `owner.md`, `house.md`, `log.md`.
After every stage: write `onboarding.md`, the whole file:
- First line, exactly this shape: `Onboarding: stage <n> of 4 done, <date>` (or `Onboarding: finished, <date>`). It shows in the
  memory index every session starts with, and a layer on top reads it to know where to pick up. No name on this line.
- Second line: `With: <first name>`, the person doing it now (the name the chat gives you for who is asking; none: ask once, a first name is plenty).
- Then one dated line per stage: done, skipped or stopped, with whom, and what happened in a few words. A take-over is a line too.

End: `log.md` (date, "welcome", stages done, what was made), then `log_run`.

## Phase 1: where are we, and with whom

1. `onboarding.md` says finished: say so in one line, and offer the things to say next (phase 6).
2. Nothing yet: say what is coming in one breath (the start words), then start stage 1.
3. A stage is done and the same person is back: "Last time we got through <stage>. Pick up with <next>?" (default: yes).
   An older `of 3` file: its stages 2 and 3 are stages 3 and 4 here; offer stage 2 once.
4. A stage is done and someone else is asking: this is a **take-over**. If a layer on top says who holds the welcome (Console keeps
   that, and shows "Take over" in the chat), believe it over the note: a tap there is the yes. Otherwise ask one question:
   "<Name> started setting up the house and got as far as <stage>. Shall I carry on from there with you?" On a yes, write
   the take-over into `onboarding.md` and continue at the next stage. On a no, stop: nothing is run twice or side by side.
5. Taking over, never start again. What the house and the first person already told you stands (rooms, the test device, quiet
   hours, the never-touch list): say it back in two lines so the new person can correct it, and ask nothing memory answers.

## Phase 2: stage 1, learn the house

- No `house.md`: run `learn-the-house` in full.
- `house.md` exists: don't ask its questions again. `house_map` and `audit`, compare; if rooms or devices changed, re-run `learn-the-house` (it replaces what changed), else show its summary.

Exit: `house.md` and `owner.md` hold the house and the owner's way; `onboarding.md` says stage 1 done. "Keep going, or stop here?"

## Phase 3: stage 2, bring in what's waiting

Run `discovered` op=search once (it only looks). If it answers that the house's own first setup isn't finished, that is the installer's
job, not this person's: say the house isn't ready for this part yet, save the stage as stopped, and go on to stage 3. Gather, asking nothing
yet: **found, not added** (every brand in that search's `discovered`, with what each needs) and **added, not set up** (`audit`: no room, or a name people
wouldn't say), minus what `house.md` says is off on purpose. If the house has speakers and no music service yet, "your music" goes on the
list too (`music-assistant`, its phase 1: one sign-in). None: "Nothing's waiting to be added.", save stage 2 done, go to stage 3.

Otherwise show ONE list: for each, a proposed name (the house's habit in `house.md`) and room (one it has, or marked new), what needs the
person ("needs you to sign in to <maker>": one tap, when its turn comes), and each safety-related one named plainly ("Side Door lock"). One
question: "Shall I set these up like this? Change any name or room, or skip any that aren't yours or that another system already runs, in
one reply." (default: yes, as listed). A safety-related one goes ahead only on a yes to it by name.

On the yes, add the plain-yes ones they kept with one `discovered` op=accept_many (flow_ids = exactly those, confirmed=true): never one
they skipped, one found after they answered, or a safety-related one (its own yes, then op=accept). Say what was and wasn't added. Check
each is reachable with `house_map`; switch nothing unless they want a test.

Then one at a time. **Added:** name and place it as agreed (`add-a-device` phase 3). **Needs the person:** `add-a-device` from its phase
2, which puts the sign-in or the code in front of them as a screen in the chat (Console's `connect`) and says what to press on the device.
**Not set up:** `registry_edit` op=rename and op=set_area (op=create_area first for a new room), then test with read-back by add-a-device's
phase 4 rules. They want to look over one device themselves: show its settings (Console's `screen`). Stuck: say so, carry on;
`device-diagnosis` at the end.

Exit: each one added, named, placed and tested, or left for later and why; `house.md` updated; `onboarding.md` says stage 2 done. "Keep going, or stop here?"

## Phase 4: stage 3, one quick win, to teach how

`routine` op=list, then take one branch.

**Some routines are on: change one they have.** Pick one that is on, harmless and easy to picture (lights, a scene, a time). Say what it
does in one sentence, offer one small change as an example ("move it to half an hour earlier", "make it dimmer"), and ask them to say the
change in their own words. Run `routines` with their words (its change path).

**None on: make a first one.** Routines that are off are leftovers for stage 4; leave them. Find 2 or 3 ideas in `house_map`, each from
devices that are there and reachable, and drop any `owner.md` rules out:

| The house has | A first routine |
|---|---|
| phones or people the house sees come and go | "when the last person leaves, the lights go off" |
| lights that change warmth, never changed | warm light in the evening, cooler in the morning |
| speakers and a calendar | a spoken heads-up before an event, outside quiet hours |
| a motion sensor no routine reads | a light comes on with motion, and off a few minutes after |
| lights and nothing on a schedule | the porch or hall light on at sunset, off at bedtime |

Offer them in one sentence each, then: "Say the one you want in your own words. That's how you'll ask for anything." Run `routines` with what they said, not with your wording.

**Either way, narrate the pattern as it happens.** Point out each of these once, in a few words:
1. It restated what you asked in one sentence before saving: if that sentence is wrong, say so.
2. It tested it and read the devices back: it only says done when the house shows it.
3. Where it lives: in the house, under the name it was given. "What routines do I have?" lists it; there is no page to go and find.
4. "Undo that" puts it back, now or any day later. Run `undo` only if they say it.

Exit: one routine made or changed, tested, and the person has heard the four points; `onboarding.md` says stage 3 done. "Keep going, or stop here?"

## Phase 5: stage 4, make it smarter, or stop

Say what comes next and go on unless they'd rather stop: "Last part: three quick questions, then I look for what would make the
biggest difference here, including what people with your kinds of devices have built." Stopping goes to phase 6.

Going on: ask at most 3, one at a time, each with examples and a default. Skip any `owner.md` answers.
1. "What do you do by hand every day that you wish just happened? Lights at bedtime, music in the morning, a plug you switch on?" (default: nothing in particular; the house's evidence will do)
2. "What do mornings and bedtimes look like here? Rough times and who's up first is plenty." (default: the edges of their quiet hours)
3. "Are you happy to buy something if it would help, or only use what you have?" (default: only what you have)

Write the answers to `owner.md`, dated, replacing anything they changed. Then run `improve-home`: it reads them, searches what others have built (or uses the community ideas whoever called you already gathered: hand them over), ranks the tidy-ups (dead devices, leftover routines, duplicates) with the ideas, pitches one, and leaves the next two or three in the house as **suggestions**: switched off, each bringing several things together, waiting in the house's chat to be tried with a tap. Tell the person where they are.

Exit: `improve-home`'s report, with its suggestions saved; `onboarding.md` says stage 4 done.

## Phase 6: the end

One short screen:
- What was set up, stage by stage, and how to undo each change.
- The ideas left as suggestions, by name, and where they wait (the house's chat; a tap tries one once).
- What it remembers now (the house, how they like things, routines, suggestions), that it is theirs to read, and how: "Ask me what I
  know about your house, and tell me to forget anything." No folder or file names unless they ask.
- 4 or 5 things they can say next: "add a device", "make a routine", "why isn't the <device> working?", "what did you change?", "explain <anything>".

Write `onboarding.md` as finished, then `log.md` and `log_run`.

## Hands off to / called from

Runs `learn-the-house`, `add-a-device` per waiting device, `music-assistant` for the music sign-in, `routines`, then `improve-home`. "Undo
that": `undo`. "Explain X": explain, then back to the same stage. A device the quick win needs is unreachable: offer another idea, and
`device-diagnosis` if wanted. Offered by the prompt when onboarding isn't finished; started by the layer on top on a yes to "Set up your home now?".

## Words for the person

- Start: "I'll set up your home in four short steps: learn the house, bring in any devices waiting to be added, make one routine together, then look for what would help most. You can stop after any of them, and if I say something you don't know, ask me to explain it."
- Between stages: "That's done. Keep going, or stop here? Say get started any time to pick up."
- Teaching: "Notice I said it back in one sentence first. That's your chance to correct me."
- Resume: "Last time we learned the house. Shall we bring in the devices that are waiting?"
- Take-over: "<Name> started this and got as far as bringing in the devices. Shall I carry on from there with you?"

## Report

Each stage: done, skipped or stopped, and with whom. Each device brought in: name, room, test, or what it still needs. The routine in one
sentence, how it was tested, and how to undo it. What `improve-home` built or left for later. How to pick up again.
