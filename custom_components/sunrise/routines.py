"""Routines: Home Assistant automations made, changed, tried and removed by asking. Uses Home Assistant's
own pieces only: its validator, its automations.yaml (the file its editor writes), automation.reload and
automation.trigger. Every save and delete is in the change log, so `undo` puts the old one back.

Suggestions (short term, routines only): op=suggest saves a routine switched off (initial_state false),
labelled "Suggested", with an id that starts `suggestion_`, without anyone's yes. It's inert: it never
fires on its own, so an agent running unattended (Console's nightly run) may make one. It may never touch
a lock, alarm, garage door, heating or anything that makes sound, nor anything not exposed to the
assistant. op=keep turns a suggestion into an ordinary routine (on, unlabelled); op=dismiss removes a
suggestion that's still off. Each is one change in the log, so `undo` works on all of them.

A suggestion made with on=true is live (owner, 2026-11-28: "once its on its on and should be running"): the
same checks and the same label, but it runs on its own trigger from the moment it's saved. It stays a
suggestion while it carries the label: op=keep takes the label off, op=dismiss removes the routine.

A suggestion has to bring things together (owner, 2026-11-29: "automations should bring together multiple
devices so that the user sees the sheer power of automation"): op=suggest refuses a routine that names
fewer than two things (`brings_together`). A routine someone asks for (op=save) can be as small as they like.

A member of the household, not an administrator, makes routines too, and so does a guest (`theirs`; owner, 2026-12-24: "let them simply use
it and build on top of it themselves"). They see, change, try and remove their own and nobody else's, each says in its
description who made it, and one may only do what they could do by asking: things that are exposed and that Home
Assistant lets them control, one by one, never a lock, alarm or garage door, and nothing the house rules (rules.py)
keep for administrators. A routine runs when nobody is there to ask, so what it may be made of is a short list, not
everything Home Assistant has.

What a step acts on (`acts_on`) is read the way Home Assistant will read it when it runs: ids in any case, a room,
a device, `all`, a script called by its own name, and what a script, scene or group moves in turn. A step that
hides what it acts on (a template for the action or for its target) counts as one that could move anything."""

from __future__ import annotations

import re
import uuid
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import is_template_string

from .house import SCRIPT_OWN, TARGET_KEYS, _record, guarded, named, nearest
from .store import Store

DOMAIN = "automation"
FILE = "automations.yaml"
ENTITY_ID = re.compile(r"\b([a-z_]+\.[a-z0-9_]+)\b")
SOUND = ("media_player.", "tts.", "notify.")
SUGGESTION = "suggestion_"
SUGGESTED_LABEL = "Suggested"
OWN_KIND = frozenset({"script", "automation", "scene", "group"})  # as well as Platform's: their actions move only their own
NOT_STEPS = frozenset({"data", "data_template", "target", "metadata"})


def _read(path: str) -> list[dict[str, Any]]:
    from homeassistant.util.yaml import load_yaml  # noqa: PLC0415

    try:
        data = load_yaml(path)
    except FileNotFoundError:
        return []
    return list(data) if isinstance(data, list) else []


def _write(path: str, rows: list[dict[str, Any]]) -> None:
    from homeassistant.util.file import write_utf8_file_atomic  # noqa: PLC0415
    from homeassistant.util.yaml import dump  # noqa: PLC0415

    write_utf8_file_atomic(path, dump(rows))


def _entity(hass: HomeAssistant, rid: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(DOMAIN, DOMAIN, rid)


def _ids(value: Any) -> list[str]:
    """The ids in a target's value: one, several with commas between, or a list."""
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return [p for v in value for p in _ids(v)] if isinstance(value, list | tuple) else []


def _templated(value: Any) -> bool:
    """Whether Home Assistant works this out when it runs. Its own test: a comment, {# #}, makes a template too."""
    return isinstance(value, str) and is_template_string(value)


def _step_acts_on(hass: HomeAssistant, step: dict[str, Any]) -> tuple[list[str], bool]:
    """What one step acts on when it runs, and whether it hides that (a template where the action or a target goes).
    Read as Home Assistant reads it: ids in any case, `all`, rooms, devices, floors and labels, a script called by
    its own name, a scene step."""
    found: list[str] = []
    if isinstance(scene := step.get("scene"), str):
        found += [] if _templated(scene) else _ids(scene.lower())
    does = step.get("action") if isinstance(step.get("action"), str) else step.get("service")
    hidden = "service_template" in step or _templated(does) or _templated(step.get("scene"))
    if not isinstance(does, str) or _templated(does):
        if "device_id" in step and isinstance(step.get("domain"), str) and isinstance(one := step.get("entity_id"), str):
            found += [eid] if (eid := er.async_resolve_entity_id(er.async_get(hass), one)) else []  # a device's own action
        return found, hidden
    domain, _, service = does.lower().partition(".")
    ents = er.async_get(hass)
    if domain == "script" and service not in SCRIPT_OWN:  # the script that was first called that, whatever it's called now
        script = ents.async_get_entity_id("script", "script", service)
        found += [script] if script else []
        hidden = hidden or not script
    target: dict[str, list[str]] = {}
    for place in (step, step.get("target"), step.get("data"), step.get("data_template")):
        hidden = hidden or not isinstance(place, dict | None)  # a target or data that is one template, worked out when it runs
        for key in TARGET_KEYS & set(place) if isinstance(place, dict) else ():
            ids = _ids(place[key])
            hidden = hidden or _templated(place[key]) or any(_templated(i) for i in ids)
            target.setdefault(key, []).extend(i for i in ids if not _templated(i))
        if isinstance(place, dict) and place is not step:
            found += sorted(named(hass, {k: v for k, v in place.items() if k not in TARGET_KEYS}))  # say, a scene's entities
    for eid in (i.lower() for i in target.pop("entity_id", [])):
        if eid == "all":  # every thing of that kind
            found += hass.states.async_entity_ids(None if domain == "homeassistant" else domain)
        elif ENTITY_ID.fullmatch(eid):
            found.append(eid)
        elif known := er.async_resolve_entity_id(ents, eid):  # named by its id in Home Assistant's registry
            found.append(known)
        elif eid != "none":
            hidden = True
    if target:
        from homeassistant.helpers.target import TargetSelection, async_extract_referenced_entity_ids  # noqa: PLC0415

        chosen = async_extract_referenced_entity_ids(hass, TargetSelection(target), expand_group=False)
        # lock.unlock on a room moves its locks; zwave_js.set_value on a device can move anything that device is.
        kind = domain in Platform or domain in OWN_KIND or hass.states.async_entity_ids_count(domain)
        found += sorted(e for e in chosen.referenced | chosen.indirectly_referenced
                        if not kind or e.split(".", 1)[0] == domain)
    return found, hidden


def acts_on(hass: HomeAssistant, actions: Any) -> tuple[list[str], bool]:
    """Every thing a routine's steps act on, and whether any step hides what it acts on."""
    found: list[str] = _things(actions)
    hidden = False

    def walk(v: Any) -> None:
        nonlocal hidden
        if isinstance(v, dict):
            ids, hides = _step_acts_on(hass, v)
            found.extend(ids)
            hidden = hidden or hides
            for k, x in v.items():
                if k not in NOT_STEPS:  # what a step sends isn't a step: a notification's button has an `action` too
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(actions)
    return list(dict.fromkeys(found)), hidden


def _things(config: Any) -> list[str]:
    """Every entity id a routine's config names under an entity_id key, wherever it sits."""
    found: list[str] = []

    def walk(v: Any, named: bool = False) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k == "entity_id")
        elif isinstance(v, list):
            for x in v:
                walk(x, named)
        elif isinstance(v, str) and named:  # in lower case, as Home Assistant reads them
            found.extend(p for p in _ids(v.lower()) if ENTITY_ID.fullmatch(p))

    walk(config)
    return list(dict.fromkeys(found))


def brings_together(hass: HomeAssistant, config: dict[str, Any]) -> int:
    """How many things a routine connects: every thing it names (a sensor or person it starts from, each
    thing it switches; a scene, a group or a whole room counts as several), plus the sun when it starts
    from sunrise or sunset. The clock isn't a thing: one lamp on a timer brings nothing together."""
    count = 0
    for eid in _things(config):
        state = hass.states.get(eid)
        members = state.attributes.get("entity_id") if state else None
        count += max(2, len(members or ())) if eid.startswith("scene.") or isinstance(members, (list, tuple)) else 1

    def walk(v: Any) -> int:
        if isinstance(v, dict):
            sun = 1 if v.get("trigger") == "sun" or v.get("platform") == "sun" or v.get("condition") == "sun" else 0
            rooms = sum(2 for k in ("area_id", "floor_id", "label_id") if v.get(k))
            return sun + rooms + sum(walk(x) for x in v.values())
        return sum(walk(x) for x in v) if isinstance(v, list) else 0

    return count + walk(config)


def _cannot(hass: HomeAssistant, actions: Any) -> list[dict[str, str]]:
    """Players and TVs a routine would switch on or off that say they can't be. Home Assistant saves such a
    routine happily and it fails the first time it runs (a TV nobody can wake from standby, 2026-12-23)."""
    from homeassistant.components.media_player import MediaPlayerEntityFeature as Can  # noqa: PLC0415

    needs = {"media_player.turn_on": (Can.TURN_ON, "the house can't switch it on"),
             "media_player.turn_off": (Can.TURN_OFF, "the house can't switch it off")}
    out: list[dict[str, str]] = []

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            action = v.get("action") or v.get("service")
            if isinstance(action, str) and action in needs:
                feature, why = needs[action]
                for eid in _things(v):
                    state = hass.states.get(eid)
                    if state and state.state != "unavailable" and not int(state.attributes.get("supported_features") or 0) & feature:
                        out.append({"id": eid, "action": action, "why": why})
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(actions)
    return out


CANNOT = ("it would fail when it runs: the things in cannot don't do what it asks. Tell the person and change it; "
          "save it as it is only if they still want it (confirmed=true)")


def check(hass: HomeAssistant, config: dict[str, Any]) -> dict[str, Any]:
    """What a routine touches: things Home Assistant doesn't have, things that can't do what it asks of them
    (`cannot`, only there when there are some), and things that need the person's yes."""
    from .rules import hides, touches  # noqa: PLC0415

    actions = config.get("actions") or config.get("action") or []
    missing = [{"id": e, "nearest": nearest(hass, e)} for e in _things(config) if hass.states.get(e) is None]
    things, hidden = acts_on(hass, actions)
    hidden = hidden or any(hides(hass, e) for e in things)
    return {"missing": missing,
            "guarded": [e for e in things if hass.states.get(e) is not None
                        and (e.startswith("climate.") or any(guarded(hass, moved) for moved in touches(hass, e)))]
                       + (["a step that works out what it acts on when it runs"] if hidden else []),
            "makes_sound": any(e.startswith(SOUND) for e in things),
            **({"cannot": cannot} if (cannot := _cannot(hass, actions)) else {})}


async def _reload(hass: HomeAssistant, rid: str) -> None:
    if not hass.services.has_service(DOMAIN, "reload"):
        raise HomeAssistantError("Home Assistant's automations aren't loaded, so the routine was saved but can't run.")
    await hass.services.async_call(DOMAIN, "reload", {"id": rid}, blocking=True)
    await hass.async_block_till_done()


async def _put(hass: HomeAssistant, rid: str, config: dict[str, Any] | None) -> dict[str, Any] | None:
    """Write (or with None, remove) one routine in automations.yaml; returns what was there before."""
    path = hass.config.path(FILE)
    rows = await hass.async_add_executor_job(_read, path)
    before = next((r for r in rows if r.get("id") == rid), None)
    rows = [r for r in rows if r.get("id") != rid]
    if config is not None:
        rows.append({"id": rid, **{k: v for k, v in config.items() if k != "id"}})
    await hass.async_add_executor_job(_write, path, rows)
    return before


LABELS = {  # name → (icon, description)
    SUGGESTED_LABEL: ("mdi:lightbulb-auto-outline", "A routine Sunrise suggested. It's a suggestion until it's kept."),
    "Adapted": ("mdi:hand-back-left-outline", "A routine Sunrise changed because someone kept overruling it by hand. "
                "Its description says what changed and why; Sunrise's undo puts it back."),
}


def _label_id(hass: HomeAssistant, create: bool, name: str = SUGGESTED_LABEL) -> str | None:
    from homeassistant.helpers import label_registry as lr  # noqa: PLC0415

    labels = lr.async_get(hass)
    found = labels.async_get_label_by_name(name)
    if found is None and create:
        icon, description = LABELS[name]
        found = labels.async_create(name, icon=icon, description=description)
    return found.label_id if found else None


def _label(hass: HomeAssistant, eid: str | None, on: bool, name: str = SUGGESTED_LABEL) -> None:
    if not eid or not (entry := er.async_get(hass).async_get(eid)) or (label := _label_id(hass, on, name)) is None:
        return
    labels = set(entry.labels) | {label} if on else set(entry.labels) - {label}
    er.async_get(hass).async_update_entity(eid, labels=labels)


def _state_of(hass: HomeAssistant, eids: list[str]) -> list[dict[str, Any]]:
    out = []
    for e in eids:
        st = hass.states.get(e)
        out.append({"id": e, "name": st.name if st else e, "now": st.state if st else "missing"})
    return out


TURNED_DOWN = "turned_down"  # the store's key: [{"when": [ids], "then": [ids]}], the last 200


def _turn_down(store: Store, row: dict[str, Any]) -> None:
    rows = store.get(TURNED_DOWN, []) or []
    if row["then"] and row not in rows:
        store.put(TURNED_DOWN, (rows + [row])[-200:])


def _labelled(hass: HomeAssistant, rid: str) -> bool:
    eid = _entity(hass, rid)
    entry = er.async_get(hass).async_get(eid) if eid else None
    return bool(entry and (label := _label_id(hass, False)) and label in entry.labels)


def _is_suggestion(hass: HomeAssistant, rid: Any, row: dict[str, Any] | None) -> bool:
    """Still a suggestion: saved off and never kept, or live and still labelled Suggested."""
    return str(rid).startswith(SUGGESTION) and row is not None and (row.get("initial_state") is False or _labelled(hass, str(rid)))


async def _suggest(hass: HomeAssistant, store: Store, config: Any, allowed, live: bool = False, kept=None) -> dict[str, Any]:
    """Save a routine labelled Suggested, with no yes: switched off (inert), or with live=True running at once.
    Never anything guarded, audible or not exposed, either way."""
    if not isinstance(config, dict) or not (config.get("alias") or "").strip():
        raise HomeAssistantError("config must be an automation (alias, triggers, conditions, actions) with a name in alias")
    from homeassistant.components.automation.config import async_validate_config_item  # noqa: PLC0415

    config = {k: v for k, v in config.items() if k not in ("id", "initial_state")}
    rid = SUGGESTION + uuid.uuid4().hex[:16]
    try:
        await async_validate_config_item(hass, rid, dict(config))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "valid": False, "why": str(exc)[:400], "saved": False}
    found = check(hass, config)
    acted, _ = acts_on(hass, config.get("actions") or config.get("action") or [])
    hidden = [e for e in acted if allowed is not None and hass.states.get(e) is not None and not allowed(e)]
    why = None
    if found["missing"]:
        why = "it names things Home Assistant doesn't have"
    elif found["guarded"] or found["makes_sound"]:
        why = "a suggestion may never move a lock, alarm, garage door or heating, or make sound"
    elif found.get("cannot"):
        why = "it asks something of a device that device can't do"
    elif hidden:
        why = "it switches things the owner hasn't exposed to voice assistants"
    elif kept and (rule := next((w for e in acted if (w := kept(e, None, True))), None)):
        why = rule
    elif not acted:
        why = "it doesn't switch anything"
    elif brings_together(hass, config) < 2:
        why = ("a suggestion has to bring at least two things together (a door, a person or the sun with a light; or "
               "several lights, a room or a scene at once): one thing on a clock isn't worth suggesting")
    if why:
        return {"ok": False, "valid": True, "saved": False, **found, "not_exposed": hidden, "why": why + "; nothing was saved"}
    if not live:
        config = {**config, "initial_state": False}
    await _put(hass, rid, config)
    await _reload(hass, rid)
    eid = _entity(hass, rid)
    _label(hass, eid, True)
    change = await _record(hass, store, op="routine_suggest", target=rid, before=None, after=config)
    st = hass.states.get(eid) if eid else None
    return {"ok": st is not None, "saved": True, "suggestion": True, "id": rid, "entity_id": eid,
            "on": bool(st and st.state == "on"), "things": acted, "change_id": change["id"], **found}


async def _suggestion_row(hass: HomeAssistant, rid: str) -> dict[str, Any]:
    if not rid.startswith(SUGGESTION):
        raise HomeAssistantError(f"{rid!r} isn't a suggestion; only routines made with op=suggest can be kept or dismissed")
    rows = await hass.async_add_executor_job(_read, hass.config.path(FILE))
    row = next((r for r in rows if r.get("id") == rid), None)
    if not row:
        raise HomeAssistantError(f"no suggestion {rid!r}; use op=list")
    return row


# --- a member's own routines ----------------------------------------------------------------------

MAKERS = "routine_makers"  # the store's key: {routine id: the id of the member who made it}
PARTS = frozenset({"alias", "description", "triggers", "trigger", "conditions", "condition", "actions", "action", "mode", "max"})
STARTS = frozenset({"state", "numeric_state", "time", "time_pattern", "sun", "zone"})  # and light.turned_on and the like
MAY_RUN = frozenset({"light", "switch", "fan", "media_player", "climate", "cover", "scene", "script", "vacuum", "humidifier", "input_boolean"})
NOT_THEIRS = frozenset({"event", "device_id", "scene", "variables", "set_conversation_response", "trigger_variables", "use_blueprint",
                        "service_template", "data_template"})


def _why_not(hass: HomeAssistant, config: Any, *, person: str, allowed, permitted, kept) -> str | None:
    """Why a member can't have this routine, or None when they can."""
    from .rules import hides, touches  # noqa: PLC0415

    if not isinstance(config, dict):
        return None  # routine() says what a config is
    if extra := sorted(set(config) - PARTS - {"id"}):
        return f"a member's routine is made of triggers, conditions and actions; {extra[0]} needs an administrator"

    def seen(eid: str) -> bool:
        """Exposed, or the person themself: "when I come home" is theirs to use."""
        state = hass.states.get(eid)
        return state is None or allowed(eid) or eid.startswith(("sun.", "zone.")) or (eid.startswith("person.") and state.attributes.get("user_id") == person)

    def walk(v: Any) -> str | None:
        if isinstance(v, list):
            return next((why for x in v if (why := walk(x))), None)
        if isinstance(v, str):
            return "templates need an administrator" if _templated(v) else None
        if not isinstance(v, dict):
            return None
        if any(_templated(k) for k in v):  # Home Assistant works out a templated key when it runs, too
            return "templates need an administrator"
        start = v.get("trigger") if isinstance(v.get("trigger"), str) else v.get("platform")
        steps = NOT_THEIRS - {"event"} if isinstance(start, str) else NOT_THEIRS  # "event" in a trigger is sunset, or arriving
        if (bad := next((k for k in v if k in steps), None)) or (bad := next((k for k in v if k in TARGET_KEYS - {"entity_id"}), None)):
            return f"it uses {bad}, which needs an administrator; name each thing by its entity id, and switch it with an action like light.turn_on"
        if isinstance(start, str) and start not in STARTS and "." not in start:
            return f"a routine that starts from {start} needs an administrator"
        if odd := next((i for i in _ids(v.get("entity_id")) if not ENTITY_ID.fullmatch(i) and not _templated(i)), None):
            return f"{odd} isn't one thing's entity id; name each thing by its entity id, in lower case, like light.den_lamp"
        if hidden := [e for e in _things(v) if not seen(e)]:
            return f"{hidden[0]} isn't exposed to voice assistants, so it can't be used here"
        does = v.get("action") if isinstance(v.get("action"), str) else v.get("service")
        if isinstance(does, str) and (why := may(does, v)):
            return why
        return next((why for x in v.values() if (why := walk(x))), None)

    def may(does: str, step: dict[str, Any]) -> str | None:
        if does.partition(".")[0] not in MAY_RUN:
            return f"{does} needs an administrator; a member's routine switches things ({', '.join(sorted(MAY_RUN))})"
        if does.startswith("script.") and does.partition(".")[2] not in SCRIPT_OWN:  # script.<its first name>: no thing to check
            return f"run a script with the action script.turn_on and the script's entity id, not {does}"
        if not (acted := set(_step_acts_on(hass, step)[0]) | named(hass, step.get("data") or {})):
            return f"{does} has to name the things it switches"
        for eid in sorted(acted):
            if hass.states.get(eid) is None:
                continue  # routine() says what's missing, with the nearest
            if not allowed(eid):
                return f"{eid} isn't exposed to voice assistants, so it can't be used here"
            if permitted is not None and not permitted(eid):
                return f"Home Assistant doesn't let this account switch {eid}"
            if any(guarded(hass, e) for e in touches(hass, eid)):
                return "a routine that moves a lock, an alarm or a garage door needs an administrator"
            if hides(hass, eid):
                return f"{eid} works out what it switches when it runs, so a routine that runs it needs an administrator"
            if why := kept(eid, None, True):
                return why
        return None

    return walk({k: v for k, v in config.items() if k not in ("id", "alias", "description")})


async def theirs(hass: HomeAssistant, store: Store, a: dict[str, Any], *, person: str, name: str, allowed, permitted, rules) -> dict[str, Any]:
    """What `routine` does for a member of the household."""
    op, rid = a.get("op") or "list", (a.get("id") or "").strip()
    makers = await hass.async_add_executor_job(store.get, MAKERS, {})
    if op == "list":
        every = (await routine(hass, store, {"op": "list"}))["routines"]
        own = [r for r in every if makers.get(r["id"]) == person]
        return {"routines": own, "count": len(own), "note": "Only the ones this person made. The house has others, which an administrator looks after."}
    if rid and makers.get(rid) != person:
        raise HomeAssistantError("they didn't make that routine, so only whoever did or an administrator can look at it or change it")
    if op in ("save", "check") and (why := rules.no_routines()):
        return {"ok": False, "saved": False, "why": why}
    if op in ("save", "check", "try"):
        config = a.get("config")
        if op == "try":
            rows = await hass.async_add_executor_job(_read, hass.config.path(FILE))
            config = {k: v for k, v in next((r for r in rows if r.get("id") == rid), {}).items() if k != "initial_state"}
        if why := _why_not(hass, config, person=person, allowed=allowed, permitted=permitted, kept=rules.why):
            return {"ok": False, **({"ran": False} if op == "try" else {"saved": False}), "why": why}
        if op == "save" and isinstance(config, dict) and (made := f"Made by {name}.") not in str(config.get("description") or ""):
            a = {**a, "config": {**config, "description": f"{config.get('description') or ''} {made}".strip()}}
    out = await routine(hass, store, a, allowed=allowed, by=name)
    if op == "save" and out.get("saved"):
        def claim() -> None:
            store.put(MAKERS, {**store.get(MAKERS, {}), out["id"]: person})

        await hass.async_add_executor_job(claim)
    return out


async def remove_made_by(hass: HomeAssistant, store: Store, person: str) -> int:
    """Take out every routine this person made, each undoable. Returns how many there were."""
    makers = await hass.async_add_executor_job(store.get, MAKERS, {})
    rows = await hass.async_add_executor_job(_read, hass.config.path(FILE)) if person in makers.values() else []
    theirs_ = [r["id"] for r in rows if makers.get(r.get("id")) == person]
    for rid in theirs_:
        await routine(hass, store, {"op": "delete", "id": rid}, by="the end of a guest's stay")
    return len(theirs_)


async def made_by_members(hass: HomeAssistant, store: Store) -> list[dict[str, Any]]:
    """Every routine a member made, with the things it switches."""
    makers = await hass.async_add_executor_job(store.get, MAKERS, {})
    rows = await hass.async_add_executor_job(_read, hass.config.path(FILE)) if makers else []
    return [{"id": r["id"], "alias": r.get("alias"), "acts_on": sorted(named(hass, r.get("actions") or r.get("action") or []))}
            for r in rows if r.get("id") in makers]


async def routine(hass: HomeAssistant, store: Store, a: dict[str, Any], allowed=None, kept=None, by: str | None = None) -> dict[str, Any]:
    op = a.get("op", "list")
    rid = (a.get("id") or "").strip()
    path = hass.config.path(FILE)
    if op == "list":
        rows = await hass.async_add_executor_job(_read, path)
        by_id = {r.get("id"): r for r in rows}
        out = []
        for st in hass.states.async_all(DOMAIN):
            i = st.attributes.get("id")
            out.append({"id": i, "entity_id": st.entity_id, "name": st.name, "on": st.state == "on",
                        "last_ran": str(st.attributes.get("last_triggered") or "never"), "editable": i in by_id,
                        **({"suggestion": True} if _is_suggestion(hass, i, by_id.get(i)) else {})})
        return {"routines": out, "count": len(out)}
    if op == "get":
        rows = await hass.async_add_executor_job(_read, path)
        row = next((r for r in rows if r.get("id") == rid), None)
        if not row:
            raise HomeAssistantError(f"no editable routine {rid!r}; use op=list")
        return {"id": rid, "config": row, "entity_id": _entity(hass, rid)}
    if op == "suggest":
        return await _suggest(hass, store, a.get("config"), allowed, live=bool(a.get("on")), kept=kept)
    if op == "keep":
        before = await _suggestion_row(hass, rid)
        after = {k: v for k, v in before.items() if k not in ("id", "initial_state")}
        await _put(hass, rid, after)
        await _reload(hass, rid)
        eid = _entity(hass, rid)
        if eid:
            await hass.services.async_call(DOMAIN, "turn_on", {"entity_id": eid}, blocking=True)
            _label(hass, eid, False)
        change = await _record(hass, store, op="routine_keep", target=rid, before=before, after=after)
        st = hass.states.get(eid) if eid else None
        return {"ok": bool(st and st.state == "on"), "kept": rid, "entity_id": eid, "on": bool(st and st.state == "on"),
                "change_id": change["id"]}
    if op == "dismiss":
        before = await _suggestion_row(hass, rid)
        if not _is_suggestion(hass, rid, before):
            raise HomeAssistantError(f"{rid!r} was kept, so it's an ordinary routine now: remove it with op=delete")
        await _put(hass, rid, None)
        if eid := _entity(hass, rid):
            er.async_get(hass).async_remove(eid)
        await _reload(hass, rid)
        # What the household turned down, so listening never offers the same pair again (listening.patterns).
        down = {"when": _things(before.get("triggers") or before.get("trigger") or []),
                "then": _things(before.get("actions") or before.get("action") or [])}
        await hass.async_add_executor_job(_turn_down, store, down)
        change = await _record(hass, store, op="routine_dismiss", target=rid, before=before, after=None)
        return {"ok": _entity(hass, rid) is None, "dismissed": rid, "change_id": change["id"]}
    if op in ("check", "save"):
        config = a.get("config")
        if not isinstance(config, dict) or not (config.get("alias") or "").strip():
            raise HomeAssistantError("config must be an automation (alias, triggers, conditions, actions) with a name in alias")
        from homeassistant.components.automation.config import async_validate_config_item  # noqa: PLC0415

        rid = rid or uuid.uuid4().hex
        try:
            await async_validate_config_item(hass, rid, dict(config))
        except Exception as exc:  # noqa: BLE001  (vol.Invalid, HomeAssistantError: all mean "not valid")
            return {"ok": False, "valid": False, "why": str(exc)[:400], "saved": False}
        found = check(hass, config)
        if op == "check" or found["missing"]:
            return {"ok": not found["missing"], "valid": True, "saved": False, **found,
                    **({"why": "it names things Home Assistant doesn't have; nothing was saved"} if found["missing"] else {})}
        if found.get("cannot") and not a.get("confirmed"):
            return {"ok": False, "valid": True, "saved": False, **found, "why": CANNOT}
        if (found["guarded"] or found["makes_sound"]) and not a.get("confirmed"):
            return {"ok": False, "valid": True, "saved": False, **found,
                    "why": "it moves a lock, alarm, garage door or heating, or makes sound; save it only after the person "
                           "says yes to exactly this (confirmed=true)"}
        before = await _put(hass, rid, config)
        await _reload(hass, rid)
        change = await _record(hass, store, op="routine_save", target=rid, before=before, after=config, **({"by": by} if by else {}))
        eid = _entity(hass, rid)
        st = hass.states.get(eid) if eid else None
        return {"ok": st is not None, "saved": True, "id": rid, "entity_id": eid, "on": bool(st and st.state == "on"),
                "change_id": change["id"], **found,
                **({} if st else {"why": "saved to automations.yaml, but Home Assistant didn't load it: its configuration may not include that file"})}
    if op == "delete":
        before = await _put(hass, rid, None)
        if before is None:
            raise HomeAssistantError(f"no editable routine {rid!r}; use op=list")
        eid = _entity(hass, rid)
        if eid:
            er.async_get(hass).async_remove(eid)
        await _reload(hass, rid)
        change = await _record(hass, store, op="routine_delete", target=rid, before=before, after=None, **({"by": by} if by else {}))
        return {"ok": _entity(hass, rid) is None, "deleted": rid, "change_id": change["id"]}
    if op == "try":
        eid = _entity(hass, rid)
        if not eid or hass.states.get(eid) is None:
            raise HomeAssistantError(f"no loaded routine {rid!r}; use op=list")
        rows = await hass.async_add_executor_job(_read, path)
        found = check(hass, next((r for r in rows if r.get("id") == rid), {}))
        if (found["guarded"] or found["makes_sound"]) and not a.get("confirmed"):
            return {"ok": False, "ran": False, **found, "why": "running it needs the person's yes (confirmed=true)"}
        await hass.services.async_call(DOMAIN, "trigger", {"entity_id": eid, "skip_condition": True}, blocking=True)
        await hass.async_block_till_done()
        st = hass.states.get(eid)
        acted = _things(next((r for r in rows if r.get("id") == rid), {}).get("actions") or [])
        return {"ok": True, "ran": True, "entity_id": eid, "last_ran": str(st.attributes.get("last_triggered") if st else None),
                "things": _state_of(hass, acted),
                "next": "things is each thing it changes, read back after the run; put them back if this was a test"}
    raise HomeAssistantError("op is list, get, check, save, delete, try, suggest, keep or dismiss")


async def undo_routine(hass: HomeAssistant, row: dict[str, Any]) -> None:
    rid, before = row["target"], row.get("before")
    await _put(hass, rid, before)
    if before is None and (eid := _entity(hass, rid)):
        er.async_get(hass).async_remove(eid)
    await _reload(hass, rid)
    if row.get("op") == "routine_adapt":
        _label(hass, _entity(hass, rid), False, "Adapted")
    if before is not None and rid.startswith(SUGGESTION) and row.get("op") in ("routine_keep", "routine_dismiss"):
        # a kept suggestion put back, or a dismissed one brought back: a suggestion again (off if it was saved off)
        if eid := _entity(hass, rid):
            if before.get("initial_state") is False:
                await hass.services.async_call(DOMAIN, "turn_off", {"entity_id": eid}, blocking=True)
            _label(hass, eid, True)
