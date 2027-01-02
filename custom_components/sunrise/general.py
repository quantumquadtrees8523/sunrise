"""A few general tools in front of everything this house can do.

An agent reads every tool's description on every step, so it gets a handful that never change: `look` (read), `act`
(switch something now), `change` (how the house is set up), `guide` (how to do a longer job well) and `notes` (memory).
Each call is turned into one call of a tool underneath, where who may do it, the yes it needs, the read-back and the
undo are, as before. What a change needs isn't in the description: `change` with only its name says it.

`OPS` is the register: a new ability is a row in it. This file knows nothing of Home Assistant. Console has a copy
of it (custom_components/console/general.py) for its own chat, with rows of its own added through `extend`; a test
there holds the two copies to each other.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
import re
from typing import Any

LOOK, ACT, CHANGE, GUIDE, NOTES = "look", "act", "change", "guide", "notes"


@dataclass(frozen=True)
class Op:
    """One thing `look` can read, `change` can change, or `act` can do by a name of its own."""

    general: str  # the tool the agent calls
    name: str  # what it asks for: look's `about`, change's `do`, act's `action`
    tool: str  # the tool underneath
    fixed: Mapping[str, Any] = field(default_factory=dict)  # always passed on
    called: str | None = None  # where the one name given (look's `name`, change's `target`) goes
    called_list: bool = False  # ... as a list
    takes: Mapping[str, str] = field(default_factory=dict)  # everything else it takes, and what each is
    needs: tuple[str, ...] = ()  # of those (or `called`), what it can't do without
    does: str = ""  # in a line, for the agent
    named: Mapping[str, Any] | None = None  # `fixed` instead, when a name was given
    asks_yes: bool = False  # takes confirmed=true after the person's yes


def _look(name: str, tool: str, does: str = "", **kw: Any) -> Op:
    return Op(LOOK, name, tool, does=does, **kw)


def _change(name: str, tool: str, does: str, **kw: Any) -> Op:
    return Op(CHANGE, name, tool, does=does, **kw)


_ROUTINE = {"config": "the automation: {alias, description, triggers, conditions, actions, mode}"}

OPS: tuple[Op, ...] = (
    _look("house", "house_map", "rooms, devices and their states; name = one room", called="room", takes={"everything": "true: hidden, settings and diagnostic things too"}),
    _look("device", "describe", "one device in full: every part, its value now, what it accepts", called="name",
          takes={"room": "its room, when two share a name", "everything": "true: also a device that can't be reached, part by part, and the ids of switched-off parts"}),
    _look("app", "describe", "an app or integration: its devices and things in full; no name lists the apps", called="app",
          takes={"device": "only this device of it", "room": "only this room", "everything": "true: everything it has"}),
    _look("problems", "diagnose_device", "why something is unreachable and what fixes it; no name = everything that is", called="target",
          takes={"power_cycled": "true after the person just turned these off and on"}),
    _look("audit", "audit", "what's dead, unnamed, without a room, doubled or left over"),
    _look("network", "network_check", "the home network, from the house's side"),
    _look("usage", "usage", "how things are used, by whom and when", takes={"days": "1 to 30"}),
    _look("changes", "changes", "what was changed here lately, with change ids", takes={"limit": "how many"}),
    _look("routines", "routine", "every routine; name = one's id, for its whole config", fixed={"op": "list"}, named={"op": "get"}, called="id"),
    _look("rules", "house_rules", "what only administrators may do here", fixed={"op": "list"}),
    _look("found", "discovered", "devices the house found that nobody added yet", fixed={"op": "list"}),
    _look("backups", "backup", "checkpoints", fixed={"op": "list"}),
    _look("updates", "update", "versions, and newer ones", fixed={"op": "status"}),
    _look("runs", "log_run", "how runs of a guide went", fixed={"op": "list"}, called="skill", takes={"below": "only under this score", "limit": "how many"}),
    _look("calls", "log_run", "the latest tool calls", fixed={"op": "calls"}, takes={"since": "unix time"}),
    # --- change
    _change("routine.check", "routine", "try a routine's config without saving it, and say what it touches", fixed={"op": "check"}, called="id", takes=_ROUTINE, needs=("config",)),
    _change("routine.save", "routine", "save a routine, new or in place of the one with this id", fixed={"op": "save"}, called="id", takes=_ROUTINE, needs=("config",), asks_yes=True),
    _change("routine.try", "routine", "run a routine once now and read back what it changed", fixed={"op": "try"}, called="id", needs=("id",), asks_yes=True),
    _change("routine.delete", "routine", "remove a routine", fixed={"op": "delete"}, called="id", needs=("id",), asks_yes=True),
    _change("routine.suggest", "routine", "save a suggestion, switched off and labelled Suggested, without a yes. Never anything guarded, audible or not shared",
            fixed={"op": "suggest"}, called="id", takes=_ROUTINE | {"on": "true saves it running: only when the owner asked for live suggestions"}, needs=("config",)),
    _change("routine.keep", "routine", "make a suggestion an ordinary routine that runs", fixed={"op": "keep"}, called="id", needs=("id",), asks_yes=True),
    _change("routine.dismiss", "routine", "remove a suggestion that's still off", fixed={"op": "dismiss"}, called="id", needs=("id",)),
    _change("follow", "routine", "lights that follow people, in every room with a motion or presence sensor: use it instead of a motion routine per room. "
            "Without `on` it says how it's doing", fixed={"op": "follow"},
            takes={"on": "true starts it, false stops it", "rooms": "the names of the only rooms it's for; [] is every room; left out, they stay as they are"}),
    _change("thing.rename", "registry_edit", "rename a device or one thing", fixed={"op": "rename"}, called="target", takes={"value": "the new name"}, needs=("target", "value")),
    _change("thing.move", "registry_edit", "put a device or a thing in a room", fixed={"op": "set_area"}, called="target", takes={"value": "the room"}, needs=("target", "value")),
    _change("thing.hide", "registry_edit", "keep one thing working but off the house's screens", fixed={"op": "hide"}, called="target", needs=("target",)),
    _change("thing.show", "registry_edit", "put a hidden thing back on the screens", fixed={"op": "show"}, called="target", needs=("target",)),
    _change("thing.disable", "registry_edit", "switch one thing off for the whole house; `used_by` names the routines that lose it", fixed={"op": "disable"}, called="target", needs=("target",)),
    _change("thing.enable", "registry_edit", "switch a disabled thing back on; it answers again at `starts`", fixed={"op": "enable"}, called="target", needs=("target",)),
    _change("thing.remove", "registry_edit", "remove a leftover whose setup was deleted", fixed={"op": "remove_entity"}, called="target", needs=("target",)),
    _change("room.create", "registry_edit", "make a room", fixed={"op": "create_area"}, called="value", needs=("value",)),
    _change("device.reconnect", "fix_device", "reload a device's integration", fixed={"op": "reload_entry"}, called="target", needs=("target",)),
    _change("device.address", "fix_device", "point the house at a device's new address; it's found by itself when you leave host out. Only where there's a helper for that kind",
            fixed={"op": "update_host"}, called="target", takes={"host": "the new address"}, needs=("target",)),
    _change("device.add", "discovered", "add a found device that needs only a yes", fixed={"op": "accept"}, called="flow_id", needs=("flow_id",), asks_yes=True),
    _change("device.add_many", "discovered", "add several with one yes to a list you showed", fixed={"op": "accept_many"}, called="flow_ids", called_list=True, needs=("flow_ids",), asks_yes=True),
    _change("device.search", "discovered", "look for devices on the network now; adds nothing", fixed={"op": "search"}),
    _change("rule.add", "house_rules", "keep something for administrators. Use it, not a note, when one says \"only I change the heating\"; pass on `say`", fixed={"op": "add"}, called="words",
            takes={"things": "entity ids it covers", "rooms": "rooms it covers", "kinds": "kinds of thing, e.g. climate, lock", "anyone_may": "actions that stay open to everyone, e.g. lock.lock",
                   "between": "the hours it holds, e.g. 21:00-07:00", "routines": "true when members may not make routines"}, needs=("words",)),
    _change("rule.remove", "house_rules", "take a house rule away", fixed={"op": "remove"}, called="id", needs=("id",)),
    _change("backup.create", "backup", "make a checkpoint, kept on this machine only, before a change that can't be undone in one step; `encrypted` says whether it is", fixed={"op": "create"}),
    _change("update.install", "update", "install an update and restart; `previous` is the undo", fixed={"op": "install"}, called="target",
            takes={"version": "a release; the latest when left out", "restart": "false to restart later"}, needs=("target",), asks_yes=True),
    _change("undo", "undo", "put a change back; `last` is the last thing switched, exactly as it was", called="change_id", needs=("change_id",)),
    _change("guide.save", "skill_update", "write a guide, new or changed", called="name",
            takes={"text": "the whole SKILL.md", "reason": "why, in one line", "author": "user (the person asked) or agent"}, needs=("name", "text", "reason")),
    _change("run.record", "log_run", "note how a run of a guide went", fixed={"op": "record"}, called="skill",
            takes={"request": "what was asked", "tried": "what you did", "outcome": "what happened, read back", "checks": "{\"R1\": true, ...}", "broke_rule": "true when a safety rule was broken", "notes": "why a check failed"}),
    _change("run.export", "log_run", "write a copy of the runs with names and addresses taken out, for the person to share by hand", fixed={"op": "export"}),
    # --- act
    Op(ACT, "undo", "undo", called="change_id", fixed={"change_id": "last"}),
)  # fmt: skip

# The seven guides, as an agent and a person name them. Their folders keep the names they always had, because a house
# may hold its own edited copy, and because the counts of what gets used go by them.
GUIDES: Mapping[str, str] = {
    "set-up": "welcome", "fix": "device-diagnosis", "routines": "routines", "ideas": "improve-home", "music": "music-assistant",
    "dashboards": "custom-cards", "teach": "build-a-skill",
}  # fmt: skip
# Longer jobs a guide sends the agent to when it comes to them. They're read by name and never listed on their own,
# except a copy the person has changed: theirs is always in sight.
PARTS: Mapping[str, str] = {
    "learn-the-house": "welcome", "add-a-device": "welcome", "wifi-diagnosis": "device-diagnosis", "undo": "device-diagnosis",
    "match-my-style": "build-a-skill",
}  # fmt: skip


@dataclass(frozen=True)
class Call:
    """One call of a tool underneath."""

    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Tell:
    """Nothing is done: this is what the agent needs to know first."""

    words: dict[str, Any]


class General:
    """The general tools over whichever tools this house has."""

    def __init__(self, ops: Iterable[Op] = OPS) -> None:
        self._ops = {(op.general, op.name): op for op in ops}

    def extend(self, ops: Iterable[Op]) -> General:
        """The same with more in it; one with the same name takes the place of what was there."""
        return General([*{**self._ops, **{(op.general, op.name): op for op in ops}}.values()])

    def ops(self, general: str, have: Collection[str]) -> list[Op]:
        return [op for (tool, _), op in self._ops.items() if tool == general and op.tool in have]

    def names(self, general: str, have: Collection[str]) -> list[str]:
        return [op.name for op in self.ops(general, have)]

    # --- what the agent reads ---

    def look_says(self, have: Collection[str]) -> str:
        return ("Read anything about the house; changes nothing. about is one of: "
                + "; ".join(f"{op.name}" + (f" ({op.does})" if op.does else "") for op in self.ops(LOOK, have))
                + ". For what a device can do, its settings or its readings: device, by the name people use.")

    def change_says(self, have: Collection[str]) -> str:
        return ("Change how the house is set up. do is one of: " + ", ".join(self.names(CHANGE, have))
                + ". Call it with only do and it tells you what that takes, and changes nothing. Most changes can be undone with the change_id they "
                "return. Administrators only, apart from someone's own routines. To switch or set something now, use act.")

    def how(self, op: Op) -> dict[str, Any]:
        """What one change takes, for an agent that asks before it makes it."""
        takes = {"target": f"{op.called.replace('_', ' ')}{'s, as a list' if op.called_list and not op.called.endswith('s') else ''}"} if op.called else {}
        needs = ["target" if n == op.called else n for n in op.needs]
        return {"do": op.name, "what": op.does, "target": takes.get("target"), "details": dict(op.takes), "needs": needs,
                "confirmed": "true once the person said yes to exactly this, where it moves a lock, door, alarm, heating or sound, adds or installs something" if op.asks_yes else None,
                "changed": False} if op.does else {"do": op.name, "changed": False}  # fmt: skip

    # --- from a general call to one underneath ---

    def resolve(self, tool: str, args: Any, have: Collection[str]) -> Call | Tell | None:
        """What a general call comes down to. None: it isn't one of these, or it already is the tool underneath."""
        args = dict(args) if isinstance(args, Mapping) else {}
        if tool == LOOK:
            return self._about(args, have)
        if tool == CHANGE:
            return self._do(args, have)
        if tool == ACT:
            return self._act(args, have)
        if tool == GUIDE:
            return self._guide(args)
        if tool == NOTES:
            return self._notes(args)
        return None

    def _about(self, args: dict[str, Any], have: Collection[str]) -> Call | Tell:
        asked = _word(args.pop("about", None) or args.pop("what", None))
        if (op := self._find(LOOK, asked, have)) is None:
            return Tell({"error": f"look can't read {asked!r}" if asked else "say what to look at in about", "about": self.names(LOOK, have)})
        return self._call(op, args, "name")

    def _do(self, args: dict[str, Any], have: Collection[str]) -> Call | Tell:
        asked = _word(args.pop("do", None) or args.pop("op", None))
        if (op := self._find(CHANGE, asked, have)) is None:
            return Tell({"error": f"there's no change called {asked!r}" if asked else "say which change in do", "do": self.names(CHANGE, have)})
        call = self._call(op, args, "target")
        if isinstance(call, Call):
            missing = [n for n in op.needs if call.args.get(n) in (None, "", [], {})]
            if missing:  # asked with its name alone, or with something left out: what it takes, and nothing done
                given = {k for k in call.args if k not in op.fixed}
                words = {k: v for k, v in self.how(op).items() if v not in (None, {}, [])}
                return Tell(words | ({"missing": ["target" if n == op.called else n for n in missing]} if given else {}))
        return call

    def _act(self, args: dict[str, Any], have: Collection[str]) -> Call | Tell | None:
        """An action of Home Assistant's own goes on as it is. One with a name here (`undo`, `music.play`) is its tool's."""
        action = _word(args.get("action"))
        if (op := self._ops.get((ACT, action))) is None or op.tool not in have:
            return None
        args.pop("action")
        ids = args.pop("entity_ids", None)
        name = args.pop("target", None) or (ids[0] if isinstance(ids, list) and len(ids) == 1 else None)
        return self._call(op, args | _mapping(args.pop("data", None)) | ({"target": name} if name else {}), "target")

    def _call(self, op: Op, args: dict[str, Any], name_key: str) -> Call | Tell:
        """One call underneath: what the op always says, the name where it goes, and only what the op takes."""
        given = {**args, **_mapping(args.pop("details", None))}
        given.pop("details", None)
        name = given.get(name_key) if name_key == op.called else given.pop(name_key, None)
        if name in (None, "") and op.called:
            name = given.get(op.called)
        confirmed = given.pop("confirmed", None)
        out = dict(op.fixed)
        if op.called and name not in (None, "", []):
            out = dict(op.named if op.named is not None else op.fixed)
            out[op.called] = (name if isinstance(name, list) else [name]) if op.called_list else name
        out |= {k: v for k, v in given.items() if k in op.takes and v is not None}
        if confirmed is not None:
            out["confirmed"] = confirmed is True
        return Call(op.tool, out)

    def _guide(self, args: dict[str, Any]) -> Call:
        name = _word(args.get("name"))
        if not name:
            return Call("list_skills", {})
        folder = GUIDES.get(name) or name
        return Call("get_skill", {"name": folder} | ({"include_references": True} if args.get("include_references") else {}))

    def _notes(self, args: dict[str, Any]) -> Call | Tell:
        op, name = _word(args.get("op")) or ("write" if args.get("text") else "read"), args.get("name")
        rest = {k: args[k] for k in ("reason", "author") if args.get(k)}
        if op in ("read", "list"):
            return Call("memory_read", {"name": name}) if name else Call("memory_list", {})
        if op == "history":
            return Call("behavior_log", {k: v for k, v in {"file": name, "commit": args.get("commit"), "limit": args.get("limit"), "diff": args.get("diff")}.items() if v})
        if op == "revert":
            return Call("behavior_revert", {"commit": args.get("commit"), **({"file": name} if name else {}), **rest}) if args.get("commit") else Tell(
                {"error": "revert needs commit: op=history lists them", "changed": False})
        if op == "delete" and name:
            return Call("memory_delete", {"name": name, "reason": "no longer needed"} | rest)
        if op == "write" and name and args.get("text"):
            return Call("memory_write", {"name": name, "text": args["text"], "reason": "noted"} | rest)
        return Tell({"error": "op is read, write (name and the whole text), delete (name), history or revert (commit)", "changed": False})

    # --- what a tool underneath says back ---

    def reworded(self, data: Any, tool: str) -> Any:
        """A result with its advice in the general tools' names: "op=list shows them" of `routine` is look about=routines."""
        ops = {op.fixed.get("op"): op for op in self._ops.values() if op.tool == tool and op.general != ACT and "op" in op.fixed}

        def called(found: re.Match[str]) -> str:
            op = ops.get(found[1])
            return found[0] if op is None else f"{op.general} {'about=' if op.general == LOOK else ''}{op.name}"

        def said(text: str) -> str:
            text = _SAID.sub(lambda m: _SAID_AS[m[1]], text if tool in ("memory_read", "memory_write") else _OP.sub(called, text))
            return text.replace("undo with this change_id", "change undo, with this change_id as target,").replace("undo takes a change_id", "change undo takes a change_id as target")

        def walk(value: Any, key: str = "") -> Any:
            if isinstance(value, dict):
                if value.get("tool") in _SAID_AS and "what" in value:  # a fix it offers: the call to make
                    op = next((o for o in self._ops.values() if o.tool == value["tool"] and o.fixed.get("op") == value.get("op")), None)
                    call = f"{op.general} {'about=' if op.general == LOOK else ''}{op.name}" if op else _SAID_AS[value["tool"]]
                    value = {"with": call} | {k: v for k, v in value.items() if k not in ("tool", "op")}
                return {k: walk(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v, key) for v in value]
            return said(value) if isinstance(value, str) and key in _GUIDANCE else value

        return walk(data)

    def named(self, general: str, args: Any, have: Collection[str]) -> Op | None:
        """Which op of `look` or `change` a call asked for."""
        args = args if isinstance(args, Mapping) else {}
        return self._find(general, _word(args.get("about" if general == LOOK else "do")), have)

    @staticmethod
    def renamed(text: str) -> str:
        """Any text with the tools underneath called by their general names."""
        return _SAID.sub(lambda m: _SAID_AS[m[1]], text)

    def _find(self, general: str, asked: str, have: Collection[str]) -> Op | None:
        """The op somebody asked for; a small slip (routine for routines, routine_save for routine.save) is forgiven."""
        have_ops = {op.name: op for op in self.ops(general, have)}
        for tried in (asked, asked.replace("_", "."), asked.replace(" ", "."), f"{asked}s", asked.removesuffix("s")):
            if tried in have_ops:
                return have_ops[tried]
        return None


# What a tool underneath calls itself and its neighbours in what it says back, as the general tools have it.
_SAID_AS = {
    "house_map": "look about=house", "diagnose_device": "look about=problems", "network_check": "look about=network", "registry_edit": "change (thing.rename, thing.move, thing.remove, ...)",
    "fix_device": "change device.reconnect", "house_rules": "change rule.add or rule.remove", "discovered": "look about=found", "memory_list": "notes op=read",
    "memory_read": "notes op=read", "memory_write": "notes op=write", "memory_delete": "notes op=delete", "behavior_log": "notes op=history",
    "behavior_revert": "notes op=revert", "list_skills": "guide", "get_skill": "guide", "skill_update": "change guide.save", "log_run": "change run.record",
}  # fmt: skip
_SAID = re.compile(rf"\b({'|'.join(_SAID_AS)})\b")
_OP = re.compile(r"\bop=([a-z_]+)")
_GUIDANCE = frozenset({"note", "next", "undo", "error", "why", "say", "then", "use"})  # never what a person or a device wrote


def _mapping(value: Any) -> dict[str, Any]:
    """An object; a small model sometimes writes one as text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _word(value: Any) -> str:
    return str(value or "").strip().lower()


# What each general tool takes, for whoever lists them: {name: (what it is, whether it has to be there, its kind)}.
# The words for look's `about` and change's `do` are `General.look_says` and `change_says`, because they depend on the house.
FIELDS: Mapping[str, Mapping[str, tuple[str, bool, type | list]]] = {
    LOOK: {"about": ("what to read: one of the names above", True, str), "name": ("the device, app, room or routine, as the person says it", False, str),
           "details": ("anything more it takes, by name, e.g. {\"room\": \"Den\", \"days\": 7}", False, dict)},
    CHANGE: {"do": ("which change", True, str), "target": ("what it's for: an id from look, or a name", False, str),
             "details": ("the rest, by name, as the call with only do tells you", False, dict), "confirmed": ("the person said yes to exactly this", False, bool)},
    GUIDE: {"name": ("the guide; left out, it lists them", False, str)},
    NOTES: {"op": ("read, write, delete, history or revert", True, str), "name": ("the file, e.g. house.md; left out, read lists them", False, str),
            "text": ("write: the whole file, Markdown, with a date on each fact", False, str), "reason": ("write, delete: why, in one line", False, str),
            "commit": ("revert: the commit, from history", False, str)},
}  # fmt: skip
GUIDE_SAYS = ("Read how to do a longer job well, before you start it: one of the guides listed in your instructions. It holds what has been learned about "
              "doing that job in a house like this one.")
NOTES_SAYS = ("The house's memory: dated Markdown notes the owner can open. Read the ones that bear on the request first; they are claims, so re-check what "
              "changes. write what will matter next time and what the person prefers (the whole file). Never a password or key: it is refused, and `next` says where it goes.")
