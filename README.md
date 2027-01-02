# Sunrise for Home Assistant

A skills harness for Home Assistant: agent skills that work on any setup, memory that makes them
yours, a guided and safe way to build your own, and a set of tools that help any agent (Claude Code, Codex, Cursor,
Claude Desktop, ChatGPT, or Home Assistant's own Assist) organize and look after your home.

It works out of the box, and you can change every part of it. It's free and open source (MIT).

- **Agent-agnostic.** You bring the agent. It reaches your house through Home Assistant's own
  MCP Server.
- **Local by default.** The integration makes no internet calls: no telemetry, no update checks,
  no cloud services. Your agent runs on a device on your home Wi-Fi and talks to Home Assistant over
  your home network.
- **Safe by rule.** Its tools never touch the router, Wi-Fi or passwords; a skill may read or change
  the router only after you sign in yourself and say yes to each change. It never locks, unlocks or
  opens anything without your yes. It takes a local checkpoint before a change, and every change can be undone.
- **Judged by you.** A skill run counts as a success only if it worked *and* a non-technical
  person would be happy with how it went ([the rubric](skills/_shared/RUBRIC.md)).

## What's inside

An agent is shown seven guides. Each is a longer job done well, read only when that job comes up.

| Guide | Folder | Use it when | Needs the internet? |
|---|---|---|---|
| set-up | `welcome` | right after install, or "get started": learns the house, adds and names the devices Home Assistant found or left without a room (one list to correct), makes one routine with you to show how asking works, then looks for what would help most if you want; asks "keep going, or stop here?" after each step and picks up where you stopped. One administrator at a time; another can take over an unfinished one from the stage it reached | only if an idea in the last step uses a cloud service |
| fix | `device-diagnosis` | a device can't be reached, is flaky, slow or wrong: finds the failing layer, fixes what software can, and looks at the hardware if you allow a camera or send a photo | only to look up the device |
| routines | `routines` | "do X when Y": restates it, checks it, saves it, runs it once to test, puts things back; change or remove one the same way. It can also suggest routines from how the house is used: each suggestion is labelled "Suggested" and saved switched off (it runs only when someone taps it) or, when the owner asked for live suggestions, switched on; it becomes an ordinary routine once kept. Evidence includes what the house heard: a door, motion sensor or person changed and someone switched a thing by hand right after | no |
| ideas | `improve-home` | "how could my home be smarter?": at most five ideas, each with evidence from your house; searches what others have built before it reasons from memory, when it has a web search tool; builds the ones you pick; never pitches the same idea twice | only for ideas that use a cloud service |
| music | `music-assistant` | "play my workout playlist in the kitchen", "connect my Spotify", "move the music to the living room": for a house where Music Assistant is already set up. The one step that is yours is signing in to your music service; then it picks each room's right player, plays with read-back, moves rooms without restarting the song, handles the usual breakages, and remembers what worked | only to reach your music service |
| dashboards | `custom-cards` | "make me a dashboard", "add a card for the lights": the house's own dashboards from a card library in its look, catalog first, stock dashboards untouched; tested, checked on a real device, undoable | only to install the build tools the first time |
| teach | `build-a-skill` | "make this repeatable": builds a skill from a request or from work just done, your way, tested | no |

Five more are parts of those. A guide sends the agent to one when it gets there, and it can be read by name; it isn't listed
on its own, unless you change it, and then your copy is.

| Part | Of | What it does | Needs the internet? |
|---|---|---|---|
| `learn-the-house` | set-up | first run, or "get to know my house": reads Home Assistant, asks at most five questions, fills memory, shows what it now knows | no |
| `add-a-device` | set-up | "I bought a new light": identifies it, sets it up as far as it can, shows you the one sign-in or code it needs on a screen in the chat (when a layer on top has one), names it, puts it in its room, tests it | only to look up the device |
| `wifi-diagnosis` | fix | devices keep dropping or won't come back: measures, fixes what the house can from its side, and only then the router: a switch-off-and-on, a read with you signed in if you know your way around it, or a short note for whoever looks after your Wi-Fi | only to look up your router and devices |
| `undo` | fix | "what did you change?", "put it back": lists recent changes and undoes them, smallest step first; "undo that" puts lights back exactly as they were | no |
| `match-my-style` | teach | "match my style", "shorter answers", "you're too wordy": measures how you write to the agent (length, tone, formatting), keeps a reply-style note in memory whose first line every agent sees on every turn, so replies match you; re-runs weekly when a layer on top schedules it, and changes the note only when your style really moves | no |

**Who the skills are written for.** Someone who isn't technical, doesn't want to learn how a home system is
wired and can't debug one. The agent does every step it can; what only a person can do (a sign-in, a button on a
device, a yes) is one tap or one sentence, and nobody is sent to a settings page or asked to type an address, a
port or a key. Sunrise has no screens of its own: where a layer on top can show one inside the chat (Console's
`connect`, `screen`, `vault` and `search`), the skills name it, and say in plain words what to do without it.
The skills never describe a maker's own screens from memory; they tell the agent to read what is in front of the
person, or to say it isn't sure.

**Building blocks.** The tools are the shared primitives: map the house, act with read-back,
diagnose, routines, checkpoint, undo, memory. The skills are repeatable jobs built on them. A
bigger request chains skills, each finishing its own check before the next starts
(`add-a-device` then `routines`; `device-diagnosis` then `wifi-diagnosis`). A handoff is one
line in a skill naming the other skill and when; there is nothing else to configure.

**Checkpoints are local.** Before a change that can't be undone in one step, Sunrise makes a
checkpoint: a backup made by Home Assistant's own backup feature, to this machine only (never a cloud
or network location). Nothing is sent anywhere.

- **What one holds:** Home Assistant's configuration folder (its settings, people's accounts, every
  integration's setup and sign-ins, `secrets.yaml`, and Sunrise's folder: your memory, skills, their
  history and the run logs) and its history database. No add-ons, no media.
- **Where:** Home Assistant's backup folder on this machine (`/config/backups` on a Container install,
  `/backup` on Home Assistant OS). It's listed in Settings → System → Backups and restores from there.
- **Encrypted when Home Assistant has a backup key.** Sunrise uses the key Home Assistant's automatic
  backups use (Settings → System → Backups; Console's recovery code is that key), with Home
  Assistant's own encryption. Without a key, or when Home Assistant is set not to encrypt backups kept
  on this system, a checkpoint isn't encrypted: anyone who can read that folder can open it. Sunrise
  says which each time (`backup` answers `encrypted`, and op=list shows it for each). Restoring an
  encrypted one asks for the key.
- **Never inside another backup.** Home Assistant leaves its backups out of later backups, so a
  checkpoint is never copied into the next one, and Sunrise never copies one anywhere else. Your memory
  and skills (`<config>/sunrise/`) are in every Home Assistant backup, so a restore brings them back.
- Sunrise doesn't delete old checkpoints; delete them in Settings → System → Backups.

`skills/_shared/HOUSE-BASICS.md` is the reference every skill follows: find, act, read back.
Without the internet a skill says what it can't look up and carries on with what it can do.

**Skills are general; your house is in memory.** A skill holds the method. What it learns about
your home (your router's pages, how your bulbs behave, which device to test on, how you like
things reported) goes into memory files, so the next run starts from there.

### Your hand wins

Routines are the house's guesses; what you just did is what you want. When a routine switches a light,
switch, fan or cover away from what someone in the house set it to in the last two hours (in the app, by
asking, at the wall), Sunrise stops that run and puts it back as you left it. Nobody is asked; Home
Assistant's logbook has a line. If the same routine keeps doing it to the same thing at about the same time
(3 days in 14), Sunrise changes that routine to leave that thing alone then: only that step, labelled
**Adapted**, with the reason added to its description and a line in `log.md`. `changes` lists it and `undo`
puts it back. Never a lock, alarm, garage door or gate.

### Lights that follow people

Off until an administrator turns it on: ask ("have the lights follow us"), or Settings → Devices & services →
Sunrise → Configure. In every room with a motion or presence sensor and exposed lights:

- **On a little ahead of you.** It learns the ways people walk here. When someone is passing through and it's likely
  which room is next, that room's lamps glow at a fifth or less, and come up fully once someone is in it. Nobody
  came: they go out again after 20 seconds.
- **Off only once you've gone into another room**, never because you're sitting still. First they dim for half a
  minute; any movement brings them back. If that happens, the room gets more patient. Home alone, the wait before
  that is 15 seconds; with others home it can't tell who stayed behind, so it's 20 minutes. If nothing has moved
  for two hours and nobody was seen leaving, it asks in the same way.
- **The way you had them.** It turns on the lamps people last used there, as bright. A room it has never seen lit it
  leaves alone, and it turns lights on only when it's dark out (or the room's own light sensor says so).
- **Your hand wins.** A room switched off with someone in it stays dark until someone switches it on, or morning.

**In some rooms only:** "have the lights follow people, just in the study". Only that room's lights are ever switched,
and only trips that say something about it are kept. It needs a sensor in at least one room next to it, since
going into another room is how it knows someone has left. Without one, the lights go off after two hours of no movement.

Any motion sensor with a room works. A Wi-Fi motion sensor with a movement score, like
[ESPectre](https://github.com/francescopace/espectre), works best. In a made-up home (`tests/simulated_house.py`), it never left someone living
alone in the dark. With two people it did so between two and eleven times in two weeks, to someone sitting very still, each time after
dimming first.
With sensors that hear clearly through every wall it guesses badly, so set their sensitivity room by room. It hasn't
been measured in a real home yet.

It runs here, with no AI service, and where people walk never leaves the machine. It keeps the last 4,096 trips from
room to room in a file of 37 kB that never grows, and none of the raw readings.

### What it keeps, and how much

The machine is small, so everything Sunrise gathers by itself has a cap, and the oldest goes first: trips between
rooms (37 kB), what follows what (10,000 times), who switches what (500 things), the change log and the run log
(2 MB each). It saves every ten minutes, and only what changed. Your memory files and skills are yours: each is
size-capped, and every edit stays in their git history.

### It notices what stopped answering

Home Assistant marks a thing unavailable the moment it misses a beat, and most of those are blips. Sunrise
watches at home, with no AI: a light, switch, lock, speaker or thermostat that was answering and has been
gone ten minutes is a problem, said once on Home Assistant's own bus (`sunrise_problem`, then
`sunrise_problem_cleared` when it's back) for whatever tells the household: Console pushes it to their
phones with **Try to fix** and **Show me how**; an automation of your own can listen too. Left out: a thing
that comes and goes by itself (a lamp on a wall switch) until it's been gone a day, anything your house's
notes (`house.md`) say is off on purpose, and anything that was never answering. Several dropping together
are one problem, the network, not several. Nothing leaves the machine.

### Suggestions bring things together

A routine Sunrise suggests (`routine` op=suggest: saved switched off, labelled **Suggested**, tried with a
tap) has to connect at least two things: a door, a person or the sun with a light; several lights, a room
or a scene at once. One lamp on a clock isn't a suggestion, and the tool refuses it. A routine you ask for
can be as small as you like.

### Updating from anywhere

A merge to `main` that raises the version publishes a release by itself (CI's `release` job, once every
check passes), and HACS offers it. Any agent an administrator connected (at home, or through Console's
relay) can then install it: `update` op=status has HACS ask GitHub right away (by itself it looks every two
days) and shows each HACS integration's installed version and latest release, naming any it couldn't check;
op=install target=Sunrise, with the person's yes, installs it through HACS, reads the version back
and restarts Home Assistant. Its answer names `previous`: installing that version is the way back. The first
install of a Sunrise that has `update` is done once by hand (HACS → Sunrise → Update, then restart).

### Memory

Plain Markdown in `<config>/sunrise/memory/` that the agent writes and you can open, edit or delete:
`owner.md`, `house.md`, `playbooks/<thing>.md`, `log.md`. In Home Assistant it shows as
`sensor.sunrise_memory` (the number of files, with each file's name, first line and when it changed).

- Every write and delete is one git commit with who, when and why, and can be put back.
- Passwords, keys and tokens are refused, and the refusal says where one goes instead: Console's vault when the house has it,
  otherwise it stays with the person. The secret itself is never repeated or logged. Files stay inside the folder, are `.md` only and are size-capped.
- The agent sees the list of files at the start of every session and is told to treat them as dated claims.

### Tools

Served as the **Sunrise** API, five tools an agent is always shown:

| Tool | What it's for |
|---|---|
| `look` | read anything: the `house`, one `device` or `app` in full, `routines`, `problems`, `changes`, `usage`, `backups` and more. Changes nothing |
| `act` | switch or set something now, then read it back: CHECKED / NOT CONFIRMED / UNREACHABLE |
| `change` | change how the house is set up: routines, names, rooms, adding a device, a checkpoint, `undo`. Asked with only `do`, it says what that takes |
| `guide` | read one of the guides above |
| `notes` | the house's memory: read, write, history, put back |

`look` about=`device` gives every part a device has, its value, the actions it accepts here with their choices and ranges
(a TV's inputs, a lamp's effects, a thermostat's modes), its settings and diagnostic readings, what is switched off, and what
isn't shared with the assistant. What it says is accepted is what `act` takes.

Underneath, each of these is one call to the same handlers as before (`house_map`, `routine`, `registry_edit`, ...; the register is
`general.py`), so who may do what, what needs a yes, the read-back and undo are the same. An agent that learned the older names
can still call them; they aren't listed. Each declares honest
read-only / destructive annotations. The API's prompt (the MCP prompt "Sunrise") carries the fixed
rules, the skills index and the memory index.

Diagnosis works the same for every integration: Home Assistant's record of the device (its maker,
model and how it connects), whether its address answers, its integration's state and errors. For a
kind of device Sunrise has a helper for (WiZ today) it can also ask the device itself and move
Home Assistant to its new address. For every other kind, the agent looks up that maker's own
steps for that model, so the advice fits the devices in your house.

### What Sunrise may touch

Sunrise sits behind Home Assistant's own permissions and never changes them:

- **Switching things:** `act` works only on what you've exposed to voice assistants (Settings → Voice
  assistants → Expose), the same list Assist follows, whoever is asking. Anything else comes back NOT
  EXPOSED, untried. Locks, alarms and garage doors also need the person's yes in the conversation.
- **Changing the setup** (names, rooms, device fixes, adding devices, undoing one
  of those, checkpoints, updates, skills, other people's routines) needs someone signed in as an administrator. A
  voice speaker can't do it, and Assist can't either.
- **House rules:** an administrator says in plain words what only administrators may do, and the house holds
  everyone else to it (below).
- **Looking:** by default an administrator's read tools can also see things that aren't exposed, read
  only, so diagnosis can say why something stopped working. To turn that off, go to Settings → Devices &
  services → Sunrise → Configure, and untick "Let Sunrise look at things that aren't exposed".
- **The room:** when a voice speaker asks, Sunrise knows the speaker's room, so "the lights" means
  that room's lights.

Who is asking decides the rest. A member gets what Home Assistant's own Assist would do for them, on
what's exposed, and routines of their own:

| Who | Can | Can't |
|---|---|---|
| **Administrator** (signed in) | everything above | |
| **Member** (signed in, not an administrator, e.g. a housemate in Console's chat) | switch what's exposed, read it back and undo that; see what's exposed (even with the option above on); make routines, and see, change, try and remove the ones they made; read the skills and memory; keep notes that are theirs or the household's (`house.md`, `log.md`, `reply-style-<their first name>.md`) | anything not exposed; another person's notes (`owner.md` and `reply-style.md` are the owner's, `…-<first name>.md` and `people/<first name>/` are that person's); other people's routines, or one with a lock, alarm or garage door; the setup (names, rooms, devices, skills, checkpoints, updates, undoing a change to it); diagnosis, the audit and the network check; an action Home Assistant keeps for administrators (restart, reload) |
| **Guest** (signed in, invited for a stay, as Console tells it) | what a member can with the things in the house: switch what's exposed, unlock too, after the same yes as anyone; make routines of their own, which are removed when their account is | read or keep notes; see how the house is used; everything a member can't |
| **Read-only account**, or one Home Assistant doesn't know | see what's exposed, read the skills | switch anything (Home Assistant lets it control nothing), remember anything |
| **Nobody signed in** (a voice speaker, Home Assistant's own unattended runs) | switch what's exposed, read, keep notes, suggest a routine | change the setup |

In tool terms, a member may use `act`, `guide`, `notes`, `look` at the house, a device, how it's used and the house rules, and
`change` for the routines they made and to note a run. A guest may use `act`, `guide`, `look` at the house and a device, and `change` for
the routines they made. Every other tool needs an administrator. A member's `act` also goes through Home Assistant's own permission check on
their account, as Assist's calls do.

**House rules.** Tell your agent what is only yours to do, the way you'd tell a person:

> Only I change the heating. Nobody but me unlocks the front door, but anyone can lock it. After nine the
> TV is off limits.

`house_rules` keeps your words and what they cover: things, whole rooms, or kinds of thing (so a speaker you
add to the office next month is covered too), what anyone may still do, and the hours. From then on `act`,
`undo` and members' routines refuse it to everyone who isn't an administrator, in code, whatever agent they
use and whatever they tell it. That includes a scene, script or group with the thing inside it. The agent is
told your words too, so it can say no in them. Things to know:

- Every administrator is exempt, not only the one who said it.
- A voice speaker can't tell who is talking, so it's held like everyone else.
- It's about asking. Buttons in Home Assistant's own screens and switches on the wall still work.
- A rule about something the house can't check ("don't tell the kids about the presents") is kept as words:
  the agents go by it, and nothing enforces it. You're told when a rule is that kind.
- A member's routine that already uses the thing keeps running. You're told which, so you can decide.

**Members' routines.** A member can ask for a routine and it starts running at once, with "Made by" and their
name in its description and in `changes`. It can only be made of things they could switch by asking, named one
by one, and never a lock, alarm or garage door. "Only I make routines here" turns this off.

Ticking Sunrise for a voice assistant never lets it do anything Assist couldn't already do.

Your skills live in `<config>/sunrise/skills/`, outside `custom_components`, so updates never
overwrite them. If you or your agent edit a built-in skill, it's yours: a product update never
replaces it.

### Your agent's behavior is a git repository you can read

`<config>/sunrise/` is a plain git repository. It tracks two things only: `skills/` and `memory/`.
Every change the agent makes to either is one commit, with its reason as the message and `agent`,
`user` or `product` as the author. Edits you make by hand are committed as yours the next time
Sunrise touches the folder.

```bash
cd /config/sunrise        # wherever your Home Assistant config lives
git log --oneline         # what changed, newest first
git show <commit>         # exactly what one change did
```

- Ask the agent "what did you change?" and it reads the same history (`behavior_log`); "put it
  back" makes a new commit that reverses one (`behavior_revert`). History is never rewritten.
- The repository has no remote. Nothing fetches or pushes; it never leaves the machine.
- Run data, logs and anything else in the folder are ignored, and memory refuses secrets, so
  there are no passwords in the history.
- It covers the agent's behavior, not the house. Renames, room moves and routines go back with
  `undo`; a checkpoint (a local Home Assistant backup) is the way back when everything is broken.
- It uses the `git` program that Home Assistant's own images include. On a hand-made install
  without git, Sunrise says so at setup instead of running without history.

## Install

Requires Home Assistant 2026.10 or newer. Works on Home Assistant OS and Container installs alike:
no add-on, no Docker changes, no token for the integration itself. There are two ways in.

### 1. Let Claude Code install it (the plugin)

```bash
claude plugin marketplace add quantumquadtrees8523/sunrise
claude plugin install connect-to-box@sunrise
claude plugin install sunrise@sunrise
```

or, inside Claude Code on version 2.1.275 or later:

```
/plugin install connect-to-box --marketplace quantumquadtrees8523/sunrise
/plugin install sunrise --marketplace quantumquadtrees8523/sunrise
```

Then run `/sunrise:install`. It first runs `/connect-to-box:connect-to-box` to find the box and
get a key-based shell on it, then backs up Home Assistant, installs HACS if it's missing, adds
Sunrise, connects Claude Code over MCP and checks it on a device you pick. You do a few things
yourself, each in a prompt Claude opens for you: copy your SSH key to the box if it isn't there,
store a Home Assistant token when the box needs one, accept HACS's terms and authorize it with
GitHub, and choose the test device. You can also run `/connect-to-box:connect-to-box` on its own
whenever you need a shell on the box. To update later, say "update sunrise" (`/sunrise:update`),
or follow [Update by hand](#update-by-hand).

| Claude-side skill | Use it when | Needs the internet? |
|---|---|---|
| `/connect-to-box:connect-to-box` | "get me onto the box": finds it, gets a key-based shell, keeps a record of how | no |
| `/sunrise:install` | installing Sunrise: checkpoint, HACS, the integration, MCP, a check on a real device | yes, to download HACS and Sunrise |
| `/sunrise:update` | "update sunrise", "is there a new version?": says what's new and asks, checkpoints, updates the box in place (one restart, your memory and edited skills kept), checks it, then updates these plugins | yes, to download the update |
| `/sunrise:explain` | "what's mDNS?" at any point, the install included: a plain-words explanation with sources, then back to the same step | only to look the idea up |

Both plugins live in [`claude-plugins/`](claude-plugins/) and run on the Claude side only. Neither
is part of what HACS installs (`custom_components/sunrise/`) or of the house skills in `skills/`,
which ship to the box.

### 2. By yourself

**HACS (custom repository):** HACS → ⋮ → Custom repositories → add
`https://github.com/quantumquadtrees8523/sunrise`, type "Integration" → download "Sunrise" →
restart Home Assistant.

**By hand:** copy `custom_components/sunrise/` into your `<config>/custom_components/` and
restart Home Assistant.

Then: Settings → Devices & services → Add integration → **Sunrise** → Submit.

## Update by hand

Sunrise has two halves that update separately: the plugins in Claude Code and the integration on
your Home Assistant box. Updating one doesn't update the other. If `/sunrise:update` isn't
available (a plugin older than 0.4.0 doesn't have it), start with the plugins.

### The plugins (on your computer)

```bash
claude plugin marketplace update sunrise
claude plugin update sunrise@sunrise
claude plugin update connect-to-box@sunrise
```

Then quit Claude Code (or the Claude app) and open it again: running sessions keep the old version.
`claude plugin list` shows the installed versions. If it shows a plugin at a scope other than
`user`, add `-s <scope>` to that plugin's update command. If you added the marketplace under
another name, `claude plugin marketplace list` shows it; use it in place of `sunrise`.

### The integration (on your box)

1. Back up Home Assistant (Settings → System → Backups).
2. Download the new version the same way you installed it:
   - **HACS** (the Marketplace on Home Assistant 2026.11 or newer): install the **Sunrise** update
     shown in Settings. If none is shown, open HACS → Sunrise → ⋮ → Update information, then
     ⋮ → Redownload.
   - **By hand:** replace the contents of `<config>/custom_components/sunrise/` with the new
     `custom_components/sunrise/`.
3. Restart Home Assistant, then reconnect your agent (in Claude Code: `/mcp` → `sunrise` →
   Reconnect).

Don't remove the Sunrise integration or the `<config>/sunrise/` folder: that folder holds your
memory files, your skills and their history. Built-in skills you haven't edited update when Home
Assistant starts; the ones you edited stay yours.

## Point your agent at it

1. Settings → Devices & services → Add integration → **Model Context Protocol Server**. Select
   "Sunrise" (you can select Assist too).
2. Your agent connects to `http://<your-home-assistant>:8123/api/mcp/sunrise`. This endpoint
   needs an administrator: create a long-lived access token (your profile → Security), or use Home
   Assistant's sign-in if your MCP client supports it.

Claude Code, signing in to Home Assistant in the browser (needs an `https://` address for Home Assistant):

```bash
claude mcp add --transport http sunrise https://<your-home-assistant>/api/mcp/sunrise
```

then `/mcp` → `sunrise` → Authenticate. Or with a token, on the home network:

```bash
claude mcp add --transport http sunrise \
  http://homeassistant.local:8123/api/mcp/sunrise --header "Authorization: Bearer $HA_TOKEN"
```

Any client that speaks MCP over Streamable HTTP works the same way.
A client that only speaks stdio (some desktop apps) can use a local bridge such as `mcp-remote`.

## Skills without the integration

Each skill is a standalone [Agent Skills](https://agentskills.io) folder (`SKILL.md` with `name`
and `description`, plus its `references/`). Install them into a coding agent with:

```bash
npx skills add quantumquadtrees8523/sunrise                       # all of them
npx skills add quantumquadtrees8523/sunrise --skill build-a-skill
```

Without the integration's tools, the skills tell the agent to use what it has (Home Assistant's
own MCP tools, ha-mcp, the REST API) and keep every rule.

## Fully offline (an option)

Everything above works on the home network alone. If you also want the model local:

- **Home Assistant's own agent:** add the Ollama integration, pick a model that supports tools,
  and in its options under "Control Home Assistant" select **Sunrise** (and Assist). Assist
  then uses these tools and the rules prompt. Small local models follow long skills less reliably.
- **A coding agent on a local model:** run a coding agent that supports local models through
  Ollama or LM Studio, with the MCP server above.

## Later: an opt-in cloud mode

There's one marked seam for a future paid tier (background and proactive work, remote access
through a relay): `custom_components/sunrise/cloud.py`. It's off by default, nothing turns
it on in this version, and it never connects. A test checks that. Where people
walk is never offered to it: trips stay on the machine, and the oldest are simply let go.

## Develop

```bash
uv venv -p 3.14 .venv && . .venv/bin/activate && uv pip install -r requirements-test.txt
python3 scripts/sync_skills.py       # after editing skills/: copies into references/ and the integration
pytest                                # from this folder
```

Run reports stay on your machine (`<config>/sunrise/runs.jsonl`; `log_run` op=export
writes a copy with names and addresses removed for you to share by hand).
