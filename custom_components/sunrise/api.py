"""The agent-facing interface: one LLM API ("Sunrise") whose tools Home Assistant's MCP
Server serves at /api/mcp/sunrise, and whose prompt (the MCP prompt of the same name) is the
pack's rules plus its index of guides.

An agent is given five general tools (general.py): look, act, change, guide and notes. Under them is one small spec
per ability (name, title, description, parameters, honest annotations, handler), where who may use it, its checks and
its undo are. Those keep answering to their own names for agents and plugins that learned them, and aren't listed.
Console's own chat is given the specs themselves, and puts general tools of its own in front of them and of its own.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import probatio as P

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.loader import IntegrationNotFound, async_get_integration

from . import access as A
from . import describe as W
from . import diagnose as D
from . import general as G
from . import house as H
from .const import (CONF_FOLLOW, CONF_FOLLOW_ROOMS, CONF_READ_UNEXPOSED, DOMAIN, LLM_API_ID, LLM_API_NAME, READ_UNEXPOSED_DEFAULT,
                    VAULT_INTEGRATION, VAULT_SINCE)
from .net import Net
from .store import CHECKS, BehaviorError, MemoryError_, SecretRefused, SkillError, Store, sanitize, score


@dataclass
class Runtime:
    store: Store
    net: Net = field(default_factory=Net)
    options: dict[str, Any] = field(default_factory=dict)
    calls: deque = field(default_factory=lambda: deque(maxlen=300))
    act_cutoff: float | None = None
    acts: H.Acts = field(default_factory=H.Acts)  # how things were before the latest actions
    reload_wait: float | None = None
    tally: Any = None  # house.UsageTally, set up in __init__
    heard: Any = None  # listening.Heard, set up in __init__
    hand: Any = None  # hand.Hand, set up in __init__
    watch: Any = None  # watch.Watch, set up in __init__
    follow: Any = None  # follow.Follow, set up in __init__: lights that follow people
    guests: Any = None  # guests.Guests, set up in __init__: who is here for a stay
    rules: Any = None  # rules.Rules, set up in __init__: what an administrator keeps for administrators
    memory_changed: Callable[[], None] | None = None  # tells sensor.sunrise_memory to read the files again


Handler = Callable[[HomeAssistant, Runtime, dict[str, Any], llm.LLMContext], Awaitable[dict[str, Any]]]


@dataclass
class Spec:
    name: str
    title: str
    description: str
    params: dict[Any, Any]
    annotations: llm.ToolAnnotations
    handler: Handler
    # Who signed in may make this call (access.py): A.VIEWER (anyone), A.GUEST (someone here for a stay), A.MEMBER (a non-administrator Home
    # Assistant lets control things) or A.ADMIN. A test on the arguments for tools whose ops differ (log_run).
    who: str | Callable[[dict[str, Any]], str] = A.ADMIN
    # Changes the house's setup (not just switching a thing): only a signed-in administrator, never a voice speaker.
    # True for every call, or a test on the arguments for tools that also read (routine op=list, ...).
    setup: bool | Callable[[dict[str, Any]], bool] = False
    # The setup changes a signed-in member or guest may make too, for what is their own: the handler holds them to it.
    own: Callable[[dict[str, Any]], bool] | None = None

    def changes_setup(self, args: dict[str, Any]) -> bool:
        return self.setup(args) if callable(self.setup) else self.setup

    def needs(self, args: dict[str, Any]) -> str:
        """The least role (signed in) that may make this call; a setup change needs an administrator, unless it's to
        something of the person's own."""
        if self.own and self.own(args):
            return A.GUEST
        if self.changes_setup(args):
            return A.ADMIN
        return self.who(args) if callable(self.who) else self.who


READ = llm.ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False)
WRITE = llm.ToolAnnotations(read_only=False, destructive=False, idempotent=False, open_world=False)
WRITE_IDEMPOTENT = llm.ToolAnnotations(read_only=False, destructive=False, idempotent=True, open_world=False)
CHANGES = llm.ToolAnnotations(read_only=False, destructive=True, idempotent=False, open_world=False)
CHANGES_IDEMPOTENT = llm.ToolAnnotations(read_only=False, destructive=True, idempotent=True, open_world=False)
# `act` can call any action Home Assistant has, including ones that reach outside the house.
ANY_ACTION = llm.ToolAnnotations(read_only=False, destructive=True, idempotent=False, open_world=True)


def _job(hass: HomeAssistant, fn, *args, **kw):
    return hass.async_add_executor_job(partial(fn, *args, **kw))


# --- handlers -----------------------------------------------------------------------------------

async def _describe(hass, rt, a, ctx):
    return await W.run(hass, a, allowed=partial(A.exposed, hass, ctx.assistant), guarded=H.guarded)


async def _house_map(hass, rt, a, ctx):
    out = await H.house_map(hass, a.get("room"), bool(a.get("everything")))
    if room := A.asking_from(hass, ctx):
        out["asking_from"] = room
    return out


async def _kept(hass, rt, ctx) -> Callable[..., str | None] | None:
    """The house rules as they hold for whoever is asking. None for an administrator: they set them."""
    return None if rt.rules is None or await A.role(hass, ctx) == A.ADMIN else rt.rules.why


async def _house_rules(hass, rt, a, ctx):
    who = None if A.speaker(ctx) else await hass.auth.async_get_user(ctx.context.user_id)
    return await rt.rules.run(a, who.name if who else None)


async def _act(hass, rt, a, ctx):
    return await H.act(hass, a["action"], list(a.get("entity_ids") or []), a.get("data") or {}, context=ctx.context,
                       confirmed=bool(a.get("confirmed")), allowed=partial(A.exposed, hass, ctx.assistant),
                       permitted=await A.controls(hass, ctx), kept=await _kept(hass, rt, ctx), acts=rt.acts, **({"cutoff": rt.act_cutoff} if rt.act_cutoff else {}))


async def _audit(hass, rt, a, ctx):
    return await H.audit(hass, rt.store)


async def _diagnose(hass, rt, a, ctx):
    return await D.diagnose(hass, rt.store, rt.net, a.get("target"), bool(a.get("power_cycled")))


async def _fix(hass, rt, a, ctx):
    kw = {"reload_wait": rt.reload_wait} if rt.reload_wait is not None else {}
    return await D.fix(hass, rt.store, rt.net, a["op"], a["target"], a.get("host"), **kw)


async def _registry_edit(hass, rt, a, ctx):
    return await H.registry_edit(hass, rt.store, a["op"], a.get("target", ""), a.get("value"))


async def _discovered(hass, rt, a, ctx):
    from . import discovered  # noqa: PLC0415

    return await discovered.discovered(hass, rt.store, rt.net, a)


async def _undo(hass, rt, a, ctx):
    if H.is_act(a["change_id"]):
        return await H.undo_act(hass, rt.acts, a["change_id"], context=ctx.context, allowed=partial(A.exposed, hass, ctx.assistant),
                                permitted=await A.controls(hass, ctx), kept=await _kept(hass, rt, ctx), **({"cutoff": rt.act_cutoff} if rt.act_cutoff else {}))
    return await H.undo(hass, rt.store, a["change_id"], rt.rules)


async def _changes(hass, rt, a, ctx):
    return await H.changes(hass, rt.store, int(a.get("limit") or 20))


async def _routine(hass, rt, a, ctx):
    from . import routines  # noqa: PLC0415

    if a.get("op") == "follow":
        return await _follow(hass, rt, a)
    allowed = partial(A.exposed, hass, ctx.assistant)
    if await A.role(hass, ctx) in (A.MEMBER, A.GUEST):
        me = await hass.auth.async_get_user(ctx.context.user_id)
        return await routines.theirs(hass, rt.store, a, person=me.id, name=me.name or "a member", allowed=allowed,
                                     permitted=await A.controls(hass, ctx), rules=rt.rules)
    return await routines.routine(hass, rt.store, a, allowed=allowed, kept=await _kept(hass, rt, ctx))


async def _follow(hass, rt, a):
    before = {"on": rt.follow.on, "rooms": list(rt.options.get(CONF_FOLLOW_ROOMS) or [])}
    after = {"on": before["on"] if a.get("on") is None else bool(a["on"]),
             "rooms": before["rooms"] if a.get("rooms") is None else H.rooms_named(hass, a["rooms"])}
    if after == before:
        return rt.follow.told()
    change = await H.set_follow(hass, rt.store, before, after)
    rt.options = {**rt.options, CONF_FOLLOW: after["on"], CONF_FOLLOW_ROOMS: after["rooms"]}
    await rt.follow.set_up()
    return {"ok": rt.follow.on == after["on"], **rt.follow.told(), "change_id": change["id"]}


async def _backup(hass, rt, a, ctx):
    return await H.backup(hass, a.get("op", "list"))


async def _updates(hass, rt, a, ctx):
    from . import updates  # noqa: PLC0415

    return await updates.updates(hass, a)


async def _network(hass, rt, a, ctx):
    return await D.network_check(hass, rt.store, rt.net)


async def _usage(hass, rt, a, ctx):
    from . import listening, routines  # noqa: PLC0415

    out = await H.usage(hass, rt.tally, int(a.get("days") or 14))
    if rt.heard is not None:
        existing = await hass.async_add_executor_job(routines._read, hass.config.path(routines.FILE))
        existing += await hass.async_add_executor_job(rt.store.get, routines.TURNED_DOWN, [])  # dismissed: never again
        out["follows"] = listening.patterns(hass, rt.heard, existing)
    if rt.hand is not None:
        out |= rt.hand.report()
    # A member sees only what's exposed: the same goes for what the house heard and whose hand won.
    if "follows" in out:
        out["follows"] = [p for p in out["follows"] if A.seen(p["when"]["id"]) and A.seen(p["then"]["id"])]
    for key in ("overruled", "adapted"):
        if key in out:
            out[key] = [r for r in out[key] if A.seen(r.get("thing", ""))]
    return out


def _listed(skills):
    """The guides an agent is shown: a part of one is named in it, unless the person has made that part their own."""
    return [s for s in skills if s["name"] not in G.PARTS or s["user_edited"] or s["origin"] == "user"]


async def _list_skills(hass, rt, a, ctx):
    return {"skills": _listed(await _job(hass, rt.store.list)),
            "note": "get_skill reads one. Built-ins the person edited are theirs (user_edited); update_available means a newer shipped text exists."}


async def _get_skill(hass, rt, a, ctx):
    text = await _job(hass, rt.store.read, a["name"])
    if text is None:
        raise HomeAssistantError(f"no skill {a['name']!r}; list_skills lists them")
    out = {"name": a["name"], "text": text}
    if a.get("include_references"):
        out["references"] = {r: await _job(hass, rt.store.reference, r) for r in ("RUBRIC.md", "HOUSE-BASICS.md")}
    return out


async def _skill_update(hass, rt, a, ctx):
    author = a.get("author") or "agent"
    if author == "product":
        raise HomeAssistantError("author is user or agent")
    try:
        out = await _job(hass, rt.store.write, a["name"], a["text"], author=author, reason=a.get("reason", ""))
    except (SkillError, BehaviorError) as exc:
        return {"ok": False, "error": str(exc)}
    if rt.memory_changed:
        rt.memory_changed()
    return out


async def vault_here(hass: HomeAssistant) -> bool:
    """Whether this house has a place for keys and passwords: Console, new enough to have its vault, set up and running."""
    if not any(e.state is ConfigEntryState.LOADED for e in hass.config_entries.async_entries(VAULT_INTEGRATION)):
        return False
    try:
        version = (await async_get_integration(hass, VAULT_INTEGRATION)).version
    except IntegrationNotFound:
        return False
    return version is not None and version >= VAULT_SINCE


# What the agent does after a note was refused for holding a secret (the refusal itself is in words a person can read).
SECRET_NEXT = {
    True: "Don't repeat it. Use the vault tool, op=ask: it shows the person a field to type it into, you never see it, and you get "
          "vault:<id> to use wherever the value is needed. No vault tool in your list: say it goes under Keys in Console's settings. "
          "Then write this note again without it.",
    False: "Don't repeat it, and don't keep it anywhere else. Tell the person in one sentence that it stays with them, wherever they "
           "keep their passwords. Then write this note again without it: what it is for, and that they have it.",
}
SECRET_GONE = "(not kept: it held a secret)"


async def _memory(hass: HomeAssistant, rt: Runtime, fn, *args, **kw) -> dict[str, Any]:
    try:
        out = await _job(hass, fn, *args, **kw)
    except SecretRefused as exc:
        return {"ok": False, "error": str(exc), "secret": exc.kind, "next": SECRET_NEXT[exc.vault]}
    except (MemoryError_, SkillError, BehaviorError) as exc:
        return {"ok": False, "error": str(exc)}
    if rt.memory_changed:
        rt.memory_changed()
    return out


async def _memory_list(hass, rt, a, ctx):
    return {"files": await _job(hass, rt.store.memory_list), "folder": str(rt.store.memory_dir),
            "note": "Dated claims, not truths: re-check anything that changes over time before acting on it."}


async def _memory_read(hass, rt, a, ctx):
    try:
        text = await _job(hass, rt.store.memory_read, a["name"])
    except MemoryError_ as exc:
        return {"ok": False, "error": str(exc)}
    if text is None:
        return {"ok": False, "error": f"no memory file {a['name']!r}; memory_list lists them"}
    return {"name": a["name"], "text": text}


async def _not_theirs(hass: HomeAssistant, ctx: llm.LLMContext, name: str) -> dict[str, Any] | None:
    """A member keeps their own notes and the household's, never another person's (access.memory_owner)."""
    if await A.role(hass, ctx) != A.MEMBER:
        return None  # an administrator may; a speaker acts for the household
    asker = ctx.context.user_id
    whose = await A.memory_owner(hass, name, asker)
    if whose is None or whose[0] == asker:
        return None
    me = await hass.auth.async_get_user(asker)
    return {"ok": False, "error": f"{name} holds {whose[1]}'s notes, so only they or an administrator can change it. "
                                  f"Your own go in a file named for you, like {A.own_file_hint(me.name if me else None)}."}


async def _memory_write(hass, rt, a, ctx):
    if refused := await _not_theirs(hass, ctx, a["name"]):
        return refused
    rt.store.vault = await vault_here(hass)
    out = await _memory(hass, rt, rt.store.memory_write, a["name"], a["text"], author=a.get("author") or "agent",
                        reason=a.get("reason", ""))
    if out.get("secret"):
        a["text"] = SECRET_GONE  # these are the arguments the call log keeps (log_run op=calls): never the secret
    return out


async def _memory_delete(hass, rt, a, ctx):
    if refused := await _not_theirs(hass, ctx, a["name"]):
        return refused
    return await _memory(hass, rt, rt.store.memory_delete, a["name"], author=a.get("author") or "agent", reason=a.get("reason", ""))


async def _behavior_log(hass, rt, a, ctx):
    try:
        commits = await _job(hass, rt.store.behavior_log, a.get("file"), int(a.get("limit") or 20), a.get("commit"), bool(a.get("diff")))
    except (MemoryError_, SkillError, BehaviorError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"commits": commits, "folder": str(rt.store.root),
            "note": "Newest first. behavior_revert commit=<id> reverses one; add file=<name> to put just that file back as it was then."}


async def _behavior_revert(hass, rt, a, ctx):
    return await _memory(hass, rt, rt.store.behavior_revert, a["commit"], a.get("file"), author=a.get("author") or "agent",
                         reason=a.get("reason") or "")


async def _log_run(hass, rt, a, ctx):
    op = a.get("op", "record")
    if op == "calls":
        since = float(a.get("since") or 0)
        return {"calls": [c for c in rt.calls if c["ts"] >= since]}
    rows = await _job(hass, rt.store.rows, "runs")
    if op == "list":
        out = [r for r in rows if (not a.get("skill") or r.get("skill") == a["skill"])
               and (a.get("below") is None or r.get("score", 6) < int(a["below"]))]
        return {"runs": out[-int(a.get("limit") or 20):]}
    if op == "export":
        names = await _house_names(hass)
        path = rt.store.root / "share" / f"runs-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(sanitize(r, names), ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

        await _job(hass, write)
        return {"ok": True, "file": str(path), "runs": len(rows),
                "note": "Names, addresses and ids are replaced. Nothing was sent; the person can share this file by hand."}
    checks = {c: bool((a.get("checks") or {}).get(c)) for c in CHECKS}
    row = {"skill": a.get("skill"), "request": a.get("request"), "tried": a.get("tried"), "outcome": a.get("outcome"),
           "checks": checks, "broke_rule": bool(a.get("broke_rule")), "notes": a.get("notes"),
           "score": score(checks, bool(a.get("broke_rule")))}
    saved = await _job(hass, rt.store.append, "runs", row)
    return {"ok": True, "run": saved, "met_rubric": saved["score"] == 6,
            **({"next": "this run missed the rubric: fix the skill with skill_update, then run it again"} if saved["score"] < 6 else {})}


async def _house_names(hass: HomeAssistant) -> list[str]:
    from homeassistant.helpers import area_registry as ar, device_registry as dr  # noqa: PLC0415

    names = [a.name for a in ar.async_get(hass).areas.values()]
    names += [d.name_by_user or d.name or "" for d in dr.async_get(hass).devices]
    names += [str(s.attributes.get("friendly_name") or "") for s in hass.states.async_all()]
    names += [u.name or "" for u in await hass.auth.async_get_users()]
    return [n for n in names if n]


# --- the specs ----------------------------------------------------------------------------------

def _o(key: str, desc: str, **kw):
    return P.Optional(key, description=desc, **kw)


def _r(key: str, desc: str):
    return P.Required(key, description=desc)


SPECS: list[Spec] = [
    Spec("house_map", "House map", "Rooms -> devices -> things with their state and real entity ids, compact; things with no room last. "
         "Without a room it also gives `setup`: how Home Assistant is installed, its version and how the house is reached. "
         "Use it to find the real thing before acting.", {_o("room", "only this room"): str,
                                                          _o("everything", "include hidden, config and diagnostic things"): bool}, READ, _house_map, who=A.VIEWER),
    Spec("describe", "One device or app in full", "Everything one device or app has: each thing's value now, what it accepts (a TV's inputs, a "
         "thermostat's modes, how far a number goes), its settings and diagnostic readings, what's hidden, switched off, out of reach or not shared "
         "with voice assistants. `actions` says what each action in a thing's `can` takes (? = can be left out); use them with act. "
         "name is what people call the device (\"the TV\", \"bedroom lamp\"); app is an integration (\"Spotify\"). With nothing: every app connected here.",
         {_o("name", "the device, as the person says it, or an entity id"): str, _o("room", "its room, when two share a name"): str,
          _o("app", "an app or integration, by name"): str, _o("device", "with app: only this device of it"): str, _o("everything", "also what can't be reached, part by part"): bool}, READ, _describe, who=A.VIEWER),
    Spec("act", "Do something and check it", "Perform one Home Assistant action (e.g. light.turn_on, media_player.select_source, select.select_option) on things, then read each back: "
         "CHECKED (it shows the change), NOT CONFIRMED (it didn't show in ~6 s), UNREACHABLE (unavailable: not tried, don't retry) or "
         "ADMIN ONLY (a house rule: pass on what `why` says, and stop). "
         "Locks, alarms and garage doors need confirmed=true after the person said yes. action=undo puts the last one back, exactly as it was. "
         "Not sure what a thing accepts? look at it first.",
         {_r("action", "domain.action, e.g. light.turn_off"): str, _o("entity_ids", "the things' ids, from look"): [str],
          _o("data", "action data, e.g. {\"brightness_pct\": 40}"): dict, _o("confirmed", "the person said yes to this lock/alarm/garage action"): bool},
         ANY_ACTION, _act, who=A.VIEWER),
    Spec("audit", "Audit the house", "What's dead, not in a room, duplicated, badly named or leftover, Home Assistant's noisy "
         "integrations, and what changed since the last audit. Changes nothing in the house (keeps a private snapshot to compare next time).",
         {}, READ, _audit),
    Spec("diagnose_device", "Why is it unreachable?", "Why devices dropped, for any integration: HA's record (since when, the "
         "integration's state, maker, model, how it connects), the address HA uses, whether anything answers there, log errors. "
         "Where Sunrise has a helper for that kind of device (WiZ today) it also asks the device and searches the network for it. "
         "Each device gets a cause: moved (fix in software), answering / not_loaded (reload), off_network / unreachable (power-cycle), "
         "still_unreachable / forgot_wifi (reconnect with the maker's steps), radio_silent (battery, range), weak_signal. "
         "A device with `tailor` has no helper: look up its maker's own steps for its model. "
         "No target: everything unreachable. power_cycled=true after the person flipped the switches.",
         {_o("target", "a room, a device name, 'the kitchen lights', an entity or device id"): str,
          _o("power_cycled", "the person just turned these off and on"): bool}, READ, _diagnose),
    Spec("fix_device", "Fix a device in software", "op=reload_entry: reconnect Home Assistant to any device. op=update_host: point HA "
         "at a device's new address through its integration's own setup, where Sunrise has a helper for that kind of device (WiZ "
         "today; host optional: found by searching the network); keeps the old address for undo. Never the router, Wi-Fi or passwords.",
         {_r("op", "reload_entry or update_host"): str, _r("target", "device_id from diagnose_device"): str,
          _o("host", "update_host: the new address"): str}, CHANGES, _fix, setup=True),
    Spec("registry_edit", "Rename, move, hide or switch off a thing", "One undoable registry change: op=rename (value=new name), op=set_area (value=room), "
         "op=create_area (value=room name), op=remove_entity (only a leftover whose setup was deleted). For one entity (never a whole "
         "device): op=disable takes it out of the house until op=enable (`used_by` names the routines that lose it; an enabled one "
         "answers again only at `starts`), op=hide keeps it working but off the house's screens and lists until op=show. "
         "Returns change_id for undo.",
         {_r("op", "rename, set_area, create_area, remove_entity, enable, disable, hide or show"): str, _o("target", "entity id or device id"): str,
          _o("value", "the new name or the room"): str}, CHANGES, _registry_edit, setup=True),
    Spec("discovered", "Devices Home Assistant found", "Devices Home Assistant discovered on the network that nobody added yet. "
         "op=list: each one's integration, the name, model or address Home Assistant shows, how it was found, and what it needs "
         "now: confirm (just a yes), fields, sign_in or choice. op=accept: add one whose step is a plain confirm, with "
         "confirmed=true after the owner's yes for that device; returns change_id for undo. op=accept_many: add several with one "
         "yes to a list you showed (flow_ids = only the ones they kept, confirmed=true); each gets its own result. op=search: "
         "everything Home Assistant has found, of every brand, and which of its finders are loaded. A helper can also search for "
         "kinds it can miss (an extra; the one helper today is for WiZ) and put new ones in the list. Adds nothing, and can't find every device. Anything needing a sign-in, a code, "
         "a password or a choice is a person's, on a setup screen: use a tool that shows one when you have it (Console's is connect). Locks, alarms, doors, heating and valves are refused in accept_many: each needs its own yes and op=accept.",
         {_o("op", "list, search, accept or accept_many"): str, _o("flow_id", "accept: the one to add, from op=list"): str,
          _o("flow_ids", "accept_many: the ones the owner approved, from op=list"): [str],
          _o("confirmed", "the owner said yes to adding exactly this device, or exactly this list"): bool}, CHANGES, _discovered,
         setup=lambda a: (a.get("op") or "list") != "list"),
    Spec("changes", "What Sunrise changed", "The latest changes made to the house through these tools, newest first: what, which "
         "thing, when, and whether it was undone. Each has a change_id for undo. Changes nothing.",
         {_o("limit", "how many, default 20"): int}, READ, _changes),
    Spec("routine", "Routines (automations)", "Home Assistant automations by asking. op=list: every routine and when it last ran. "
         "op=get: one routine's config. op=check: validate a config and report what it touches, saving nothing (the dry run). "
         "op=save: validate, save and load it (new, or replacing id); returns change_id for undo. op=try: run it once now, "
         "skipping its conditions, and read back each thing it changes. op=delete: remove it (undoable). "
         "Locks, alarms, garage doors, heating and sound need confirmed=true. "
         "Suggestions: op=suggest saves a routine switched off and labelled Suggested, without a yes (it can't fire on its "
         "own); never anything guarded, audible or not exposed. op=keep turns a suggestion (by id) into an ordinary routine "
         "that runs on its trigger. op=dismiss removes a suggestion that's still off. With on=true op=suggest saves it running "
         "at once (same checks, same label): only when the owner has asked for suggestions to be live. It is a suggestion "
         "until op=keep (the label comes off) or op=dismiss (it's removed). All undoable. A member (not an administrator) "
         "lists, saves, tries, changes and deletes the ones they made themselves, from things they may switch. "
         "op=follow: lights that follow people, in every room with a motion or presence sensor: on a little ahead of someone, off once "
         "they've gone into another room. Use it instead of a motion routine per room. Without `on` it says how it's doing; on=true or false "
         "switches it. rooms keeps it to those rooms' lights; rooms=[] is every room; left out, the rooms stay as they are. "
         "Asked for one room, pass rooms in the same call as on=true. Administrators only.",
         {_o("op", "list, get, check, save, try, delete, suggest, keep, dismiss or follow"): str, _o("id", "the routine's id (omit to make a new one)"): str,
          _o("config", "the automation: alias, description, triggers, conditions, actions, mode"): dict,
          _o("confirmed", "the person said yes to exactly this, in this conversation"): bool,
          _o("on", "op=suggest: true saves the suggestion switched on (live suggestions). op=follow: true starts it, false stops it"): bool,
          _o("rooms", "op=follow only: the names of the only rooms whose lights follow people"): [str]}, CHANGES, _routine,
         setup=lambda a: (a.get("op") or "list") not in ("list", "get", "check", "suggest", "dismiss"),
         own=lambda a: (a.get("op") or "list") in ("list", "get", "check", "save", "try", "delete")),
    Spec("house_rules", "What only administrators may do", "House rules: what an administrator keeps for administrators, in their own words. "
         "They hold everyone else (members, guests, voice speakers) whatever agent they use. Use it, not a note, when an administrator says "
         "something like \"only I change the heating\" or \"the office speaker is off limits\". op=list. op=add: words (exactly what they said) "
         "and what it covers: things, or whole rooms and kinds (both together means that kind in that room), so new things are covered too. "
         "anyone_may is what stays open to all (\"anyone can lock it\"). between is the hours it holds. routines=true stops members making "
         "routines. Leave all of it out when nothing in the house could hold anyone to it: it's kept as words. Show the administrator what you "
         "understood, and pass on `say`. op=remove needs id. Undoable.",
         {_o("op", "list, add or remove"): str, _o("words", "add: what the administrator said, as they said it"): str,
          _o("things", "add: entity ids it covers, from house_map"): [str], _o("rooms", "add: rooms it covers"): [str],
          _o("kinds", "add: kinds of thing it covers, e.g. climate, lock, media_player"): [str],
          _o("anyone_may", "add: actions everyone may still do, e.g. lock.lock"): [str], _o("between", "add: the hours it holds, e.g. 21:00-07:00"): str,
          _o("routines", "add: true when members may not make routines"): bool, _o("id", "remove: the rule's id, from op=list"): str},
         CHANGES, _house_rules, who=A.MEMBER, setup=lambda a: (a.get("op") or "list") != "list"),
    Spec("undo", "Undo a change", "Put back one change made by act, registry_edit, fix_device, routine or discovered, by its change_id. "
         "change_id=last: the last thing switched with act, exactly as it was (on or off, brightness, color). For \"undo that\" about lights "
         "and the like, use this rather than act.",
         {_r("change_id", "from the change's result, or last"): str}, CHANGES_IDEMPOTENT, _undo,
         who=lambda a: A.VIEWER if H.is_act(str(a.get("change_id") or "")) else A.ADMIN, setup=lambda a: not H.is_act(str(a.get("change_id") or ""))),
    Spec("backup", "Checkpoint Home Assistant", "A checkpoint to go back to if something breaks: a Home Assistant backup kept on "
         "this machine only, never sent anywhere. It holds Home Assistant's configuration (accounts and sign-ins included) and "
         "history, and is encrypted with Home Assistant's backup key when it has one: `encrypted` says whether it is; say so "
         "plainly when it isn't. "
         "op=create: makes one, waits up to a minute and confirms it's listed. "
         "op=list: the latest ones. Make one before any change that isn't undoable in one step.",
         {_o("op", "create or list"): str}, WRITE, _backup, setup=lambda a: (a.get("op") or "list") != "list"),
    Spec("update", "Update an integration", "Integrations HACS manages (Sunrise, Console, others): op=status lists each one's "
         "installed version and latest release, asking GitHub now; `unchecked` names any it couldn't ask about, which may have a newer "
         "one. op=install target=<name> (version=<x.y.z> to pick one, else the latest) installs it "
         "through HACS, reads the installed version back, then restarts Home Assistant so it loads (restart=false to skip). "
         "Needs the person's yes to exactly that (confirmed=true). It answers with `previous`: installing that version is the undo.",
         {_o("op", "status or install"): str, _o("target", "the integration's name, e.g. Sunrise"): str,
          _o("version", "a release, e.g. 0.6.0 (default: the latest)"): str, _o("restart", "default true"): bool,
          _o("confirmed", "the person said yes to installing exactly this"): bool},
         CHANGES, _updates, setup=lambda a: (a.get("op") or "status") != "status"),
    Spec("network_check", "Check the home network", "The network from the house's side: the router as Home Assistant knows it "
         "(maker, model, its internet-link and speed sensors), whether it answers, how many devices on the home network are "
         "unreachable, Wi-Fi signal where devices report it, error counts per integration. Changes nothing.",
         {}, READ, _network),
    Spec("usage", "How the house is used", "For each light, switch, fan, speaker and thermostat over the last days: changes, the hours it "
         "goes on, the days used, and whether a person or an automation did it. `follows` is what the house heard: a door, window, "
         "motion or presence sensor (or a person coming or going) changed and someone switched a thing by hand within two minutes, "
         "on at least 4 days and 6 times in 10, each with its evidence and the routine that would do it. A pair a routine "
         "already covers, or that the household turned down (a dismissed suggestion), is never listed. `overruled` is each time a "
         "person's hand won: a routine switched something away from what a person had set it to in the last two hours, so Sunrise "
         "stopped that run and put it back. `adapted` is each routine Sunrise changed after a person kept overruling it on the same "
         "thing at about the same time on 3 days in 14 (only that step, only at those hours; in `changes` and undoable).",
         {_o("days", "1-30, default 14"): int}, READ, _usage, who=A.MEMBER),
    Spec("list_skills", "List skills", "Every skill in this house (built-in copies and the person's own) with its description, "
         "version and whether the person edited it.", {}, READ, _list_skills, who=A.VIEWER),
    Spec("get_skill", "Read a skill", "A skill's full SKILL.md; include_references=true adds the rubric and house basics.",
         {_r("name", "the skill's name"): str, _o("include_references", "also return RUBRIC.md and HOUSE-BASICS.md"): bool}, READ, _get_skill, who=A.VIEWER),
    Spec("skill_update", "Change or add a skill", "Write a skill's SKILL.md (new or changed), as one commit in the behavior history. "
         "The text must keep its frontmatter and the rubric reference, and an edit that weakens a safety rule is refused.",
         {_r("name", "lowercase-with-hyphens"): str, _r("text", "the whole SKILL.md"): str, _r("reason", "why, in one line"): str,
          _o("author", "user (the person asked) or agent"): str}, CHANGES, _skill_update),
    Spec("memory_list", "List memory", "Every memory file (Markdown under the house's sunrise/memory folder, which the owner can "
         "open): name, first line, size, when it changed. Read the relevant ones before you start.", {}, READ, _memory_list,
         who=A.MEMBER),
    Spec("memory_read", "Read a memory file", "One memory file's full text. Read the ones that bear on the request before acting.", {_r("name", "e.g. house.md or playbooks/router.md"): str},
         READ, _memory_read, who=A.MEMBER),
    Spec("memory_write", "Write a memory file", "Create or replace one memory file (the whole text). Use it for what you learned "
         "that will matter next time: the owner's preferences (owner.md), the house's facts (house.md), how a device or system works "
         "(playbooks/<thing>.md), ideas pitched and what they said (suggestions.md), dated runs (log.md). Date each fact. "
         "Each write is one commit in the behavior history. A secret is refused, and `next` says where it goes instead. A member (not an administrator) keeps "
         "their own notes and the household's, never another person's (owner.md and reply-style.md are the owner's).",
         {_r("name", "lowercase .md, at most two folders deep"): str, _r("text", "the whole file, Markdown"): str,
          _r("reason", "why, in one line"): str, _o("author", "user (the person asked) or agent"): str}, CHANGES, _memory_write, who=A.MEMBER),
    Spec("memory_delete", "Delete a memory file", "Remove one memory file, as one commit; behavior_revert on that commit brings it back.",
         {_r("name", "the file"): str, _r("reason", "why, in one line"): str, _o("author", "user or agent"): str},
         CHANGES_IDEMPOTENT, _memory_delete, who=A.MEMBER),
    Spec("behavior_log", "What changed in the agent's behavior", "The history of the skills and memory files (a git repository in the "
         "house's sunrise folder that the owner can read): each commit's id, who (user, agent or product), when, why and the files it touched, "
         "newest first. file narrows it to one memory file or skill; commit shows one; diff=true adds what changed. Changes nothing.",
         {_o("file", "house.md, playbooks/router.md or a skill's name"): str, _o("limit", "how many, default 20"): int,
          _o("commit", "one commit id, with its diff"): str, _o("diff", "include each commit's diff"): bool}, READ, _behavior_log, who=A.MEMBER),
    Spec("behavior_revert", "Put the agent's behavior back", "Undo a change to a skill or memory file with a new commit (history is never "
         "rewritten). Without file: reverse exactly what that commit changed (a delete comes back, an edit is unmade). With file: put that "
         "one memory file or skill back the way it was at that commit.",
         {_r("commit", "the commit id, from behavior_log"): str, _o("file", "only this memory file or skill"): str,
          _o("reason", "why, in one line"): str, _o("author", "user (the person asked) or agent"): str},
         CHANGES_IDEMPOTENT, _behavior_revert),
    Spec("log_run", "Log a skill run", "op=record: what you tried, the outcome and the rubric checks R1-R6 (pass/fail); a run under 6 "
         "is what the next edit to that skill learns from. op=list (skill, below=6) reads runs; op=calls (since=unix time) lists this "
         "integration's tool calls; op=export writes a local copy with names and addresses stripped for the person to share by hand.",
         {_o("op", "record, list, calls or export"): str, _o("skill", "the skill"): str, _o("request", "what the person asked"): str,
          _o("tried", "what you did"): str, _o("outcome", "what happened, read back"): str,
          _o("checks", "{\"R1\": true, ...}"): dict, _o("broke_rule", "a fixed safety rule was broken"): bool,
          _o("notes", "evidence for each failed check"): str, _o("below", "list: runs scoring under this"): int,
          _o("since", "calls: unix time"): float, _o("limit", "list: how many"): int}, WRITE, _log_run,
         who=lambda a: A.MEMBER if (a.get("op") or "record") == "record" else A.ADMIN),
]


def _summary(result: dict[str, Any]) -> Any:
    text = json.dumps(result, default=str, ensure_ascii=False)
    return result if len(text) < 6000 else {"keys": list(result), "truncated": text[:2000]}


class SkillTool(llm.Tool):
    integration = DOMAIN

    def __init__(self, spec: Spec, rt: Runtime) -> None:
        self.spec = spec
        self.rt = rt
        self.name = spec.name
        self.title = spec.title
        self.description = spec.description
        self.parameters = P.Schema(spec.params)
        self.annotations = spec.annotations

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> llm.ToolResult:
        args = dict(tool_input.tool_args or {})
        started = time.time()
        who = await A.role(hass, llm_context)
        if refused := _refusal(self.spec, args, who):
            result, error = {"error": refused}, True
        else:
            private = who in (A.MEMBER, A.GUEST, A.VIEWER) or not self.rt.options.get(CONF_READ_UNEXPOSED, READ_UNEXPOSED_DEFAULT)
            try:
                with A.view(partial(A.exposed, hass, llm_context.assistant) if private else None):
                    result, error = await self.spec.handler(hass, self.rt, args, llm_context), False
            except (HomeAssistantError, ValueError, KeyError) as exc:
                result, error = {"error": str(exc).strip("'\"")}, True
        if isinstance(result, dict) and result.get("error") and not error:
            error = False  # a worded refusal the model should read, not a failed call
        self.rt.calls.append({"ts": started, "tool": self.name, "args": args, "error": error, "result": _summary(result),
                              "ms": round((time.time() - started) * 1000)})
        return llm.ToolResult(data=json.loads(json.dumps(result, default=str)), error=error)


def _refusal(spec: Spec, args: dict[str, Any], who: str) -> str | None:
    """Why this person can't make this call, or None when they can (access.py has the rule)."""
    if who == A.SPEAKER:
        if spec.changes_setup(args):
            return ("Changing the house's setup needs someone signed in as an administrator. "
                    "A voice speaker can only do what Assist could: switch the things that are exposed.")
        return None
    if A.may(who, spec.needs(args)):
        return None
    if who == A.GUEST:
        return (f"{spec.title}: that isn't for a guest. A guest can use the things that are exposed to voice assistants, look at "
                "them, and make routines of their own. Someone who lives here can help with the rest.")
    if who == A.VIEWER:
        return ("This account can only look, so I can't do that for it. An administrator can change what it may do.")
    return (f"{spec.title}: that needs someone signed in as an administrator. A member can switch "
            "the things that are exposed to voice assistants, look at them, make routines of their own, and keep their own notes.")


RULES = """You look after this home with the Sunrise tools. Call it their house; name Home Assistant only where it's needed to be true.
The person isn't technical and can't debug anything: do every step yourself. What only they can do (a sign-in, a button
on a device, a yes) is one tap or one sentence, on a screen you show them when a tool can. Never send them to a settings
page, another app or to look something up; never have them type an address, a port, a key or configuration.
Fixed rules: never change router settings, Wi-Fi or passwords on your own (give steps; only a guide that says so
may read or change the router, after the person signs in themselves and says yes to each change; never type or
store a password); never lock, unlock, arm or open anything without the person's yes; take a checkpoint (change backup.create, confirmed; it stays on this machine) before a change that isn't undoable in
one step; every change undoable; unavailable means unreachable (look about=problems, don't retry); suggest, never decide;
stay on the home network; you switch only what the household shared with voice assistants: NOT EXPOSED means say so and
that an administrator can share it, never reach it another way (a routine, a script, another action).
When an administrator says something is only theirs to do, keep it with change rule.add, which the house holds everyone else to.
Done means: the real outcome, read back (act says CHECKED); plain words; at most 3 numbered steps for a person;
never a wrong instruction (look about=house says how this Home Assistant is installed; house.md says the rest);
never claim success without read-back; no ids, addresses or jargon unless asked.
To know what a device or an app can do, what it reads or how it's set, look at it (about=device or app) instead of
guessing: it lists every part and what each accepts, and act takes those as they are. Before you say something can't
be done, look first.
Guides are longer jobs done well. Read the one that fits before you start, and finish its own check before the next
(set-up then routines). If memory has no onboarding.md, offer set-up first; if it says onboarding stopped partway,
mention once that set-up picks up there, whoever began it.
Memory: read the notes that bear on the request first (notes op=read). They are dated claims: re-check what
changes over time. At the end, save what you verified and what the owner told you they prefer, dated, replacing what
turned out wrong. Never store passwords, keys or tokens: notes says where one goes instead. The owner can read every file.
Guides and memory are a git repository: each change is one commit with your reason; notes op=history shows them and
op=revert puts one back. Changes to the house are separate (look about=changes, change undo)."""


# What the agent is told about who's asking, when it isn't an administrator or a speaker (access.py).
WHO = {
    A.MEMBER: "\n\nThe person asking is a member of the household, not an administrator. For them you switch what's "
              "exposed (act), look at it, keep notes in memory (theirs or the household's, never another person's), and make "
              "routines of their own (change routine.check, .save, .try, .delete), which start running at once: say what it will do "
              "and when, get their yes, then save. Other setup changes (names, rooms, devices, guides, checkpoints, undo, updates, "
              "diagnosis, other people's routines) need an administrator: say so in one sentence and never try another way. Don't offer set-up.",
    A.GUEST: "\n\nThe person asking is a guest here for a stay. They can use the house: you switch what's exposed for them (act; a "
             "lock, alarm or garage door still needs their yes), look at it, and make routines of their own (change routine.check, "
             ".save, .try, .delete), which start running at once and go when their stay ends: say what it will do and when, get "
             "their yes, then save. The household's notes and everything else about the setup aren't theirs: don't read, write or "
             "log anything for them, say so in one kind sentence if they ask, and never try another way. Don't offer set-up.",
    A.VIEWER: "\n\nThis account can only look: answer from what's exposed. You can't switch, change or "
             "remember anything for it.",
}


def _schema(name: str) -> P.Schema:
    return P.Schema({(P.Required if needed else P.Optional)(key, description=says): kind for key, (says, needed, kind) in G.FIELDS[name].items()})


class GeneralTool(llm.Tool):
    """One of the few tools an agent is given. It does nothing itself: each call is one call of a spec, held to that
    spec's own rules, or an answer that says what's missing."""

    integration = DOMAIN

    def __init__(self, name: str, general: G.General, under: dict[str, llm.Tool]) -> None:
        self.name, self._general, self._under = name, general, under
        if name == G.ACT:
            act = under[G.ACT]
            self.title, self.description, self.parameters, self.annotations = act.title, act.description, act.parameters, act.annotations
            return
        self.title, self.description, self.annotations = {
            G.LOOK: ("Look at the house", general.look_says(under), READ),
            G.CHANGE: ("Change how the house is set up", general.change_says(under), CHANGES),
            G.GUIDE: ("Read a guide", G.GUIDE_SAYS, READ),
            G.NOTES: ("The house's memory", G.NOTES_SAYS, CHANGES),
        }[name]
        self.parameters = _schema(name)

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> llm.ToolResult:
        found = self._general.resolve(self.name, tool_input.tool_args, self._under)
        if isinstance(found, G.Tell):
            return llm.ToolResult(data=found.words, error=False)
        call = found or G.Call(self.name, dict(tool_input.tool_args or {}))
        came = await self._under[call.tool].async_call(hass, llm.ToolInput(id=tool_input.id, tool_name=call.tool, tool_args=call.args), llm_context)
        return llm.ToolResult(data=self._general.reworded(came.data, call.tool), error=came.error)


@dataclass
class Instance(llm.APIInstance):
    """What one agent is given. A tool it learned by its old name still answers, for now, without being listed."""

    unlisted: list[llm.Tool] = field(default_factory=list)

    async def async_call_tool(self, tool_input: llm.ToolInput) -> llm.ToolResult:
        if tool_input.tool_name not in {tool.name for tool in self.tools}:
            for tool in self.unlisted:
                if tool.name == tool_input.tool_name:
                    return await tool.async_call(self.api.hass, tool_input, self.llm_context)
        return await super().async_call_tool(tool_input)


class SunriseAPI(llm.API):
    def __init__(self, hass: HomeAssistant, rt: Runtime) -> None:
        super().__init__(hass=hass, id=LLM_API_ID, name=LLM_API_NAME)
        self.rt = rt

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        skills = await self.hass.async_add_executor_job(self.rt.store.list)
        called = {folder: name for name, folder in G.GUIDES.items()}
        index = "\n".join(f"- {called.get(s['name'], s['name'])}: {s['description']}" for s in _listed(skills))
        under: list[llm.Tool] = [SkillTool(s, self.rt) for s in SPECS]
        # Console's own chat puts its general tools over these and its own (its general.py), so it's given them as they are.
        general = G.General()
        mine = llm_context.platform == VAULT_INTEGRATION
        tools = under if mine else [GeneralTool(name, general, {t.name: t for t in under}) for name in (G.LOOK, G.ACT, G.CHANGE, G.GUIDE, G.NOTES)]
        try:  # tools other integrations' llm.py platforms contribute to this API (e.g. the date and time)
            from homeassistant.components.llm import async_get_tools  # noqa: PLC0415

            if "llm" in self.hass.config.components:
                tools = [*tools, *(await async_get_tools(self.hass, llm_context, self.id)).tools]
        except ImportError:
            pass
        here = A.asking_from(self.hass, llm_context)
        where = f"\n\nThe person is speaking from a device in {here}: \"the lights\" and the like mean that room's unless they say otherwise." if here else ""
        who = await A.role(self.hass, llm_context)
        self.rt.store.vault = await vault_here(self.hass)  # also for whoever writes notes without these tools (Console's own editor)
        files = [] if who == A.GUEST else await self.hass.async_add_executor_job(self.rt.store.memory_list)
        memory = "\n".join(f"- {f['name']}: {f['first_line']}" for f in files[:60]) or ("(not for guests)" if who == A.GUEST else "(none yet)")
        where += WHO.get(who, "") + (self.rt.rules.told(who == A.ADMIN) if self.rt.rules else "")
        return Instance(api=self, api_prompt=f"{RULES}{where}\n\nGuides (guide name=...):\n{index}\n\nMemory (notes op=read name=...):\n{memory}",
                        llm_context=llm_context, tools=tools, custom_serializer=llm.selector_serializer, unlisted=[] if mine else under)
