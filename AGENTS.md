# Agent notes

This is Sunrise: the tools and skills an agent uses to run a house through Home Assistant.

**Quality is the first requirement.** Before you design, write or review anything a household sees, hears or
waits for, read
[PRINCIPLES.md](https://github.com/quantumquadtrees8523/console-integration/blob/main/PRINCIPLES.md) in
`console-integration`. It holds for every Console repo: how we treat people (from Four Seasons), how things
look and work (from Apple), and the checklist to pass before calling something done.

What that asks of a tool here:

- **It does the step, then checks it happened.** A tool reads the house back and reports what is true, never
  what it hoped for.
- **It catches a mistake before the household does.** `routine` says a routine can't work before saving it,
  not at sunset when it fails.
- **Its "no" is the start of the answer.** `why` says in plain words what stopped it and what to do instead,
  so the agent can say it to someone who has never opened a settings page.
- **It can be put back.** Every change is in the log and `undo` works on it. Switching things can be put back too,
  exactly as they were, by whoever may switch them; that is kept in memory and never written down.
- **It asks for a yes only when it matters:** locks, alarms, garage doors, heating, sound.

**The box is small.** Whatever Sunrise gathers by itself follows "The box is small" in that same file: a cap on
everything, a circular buffer (`ring.py`) for what never stops arriving, written seldom and only what's new, and what
falls out offered to the opt-in cloud (`cloud.py`, which nothing implements yet), except
where people walk, which stays on the box. A new file in the data folder goes
into `tests/test_small_box.py`, which fills them all and weighs the folder. Not capped yet: the git history of
skills and memory, which grows only when one of those is edited.

How we work: one branch and one pull request per change, CI is the gate, and a behavior is done only when a
test proves it. Raise `version` in `custom_components/sunrise/manifest.json` to release.
