"""Discovered devices: what Home Assistant found on the network but nobody added yet (its
Settings → Devices & services → Discovered list). Lists them with what each still needs, and accepts
one only when its current step is a plain confirm: never a field, a sign-in, a code or a password.
Those are a person's to give, on a setup screen: the refusal says which tool shows one (Console's `connect`).
`accept_many` adds the devices on a list the owner approved, one by one: guarded ones are left out, each
needs its own yes. `search` returns what Home Assistant found, of every brand, and which of its
finders are loaded; device helpers (helpers.py) only add kinds it can miss to that same list. It adds nothing. An accepted device is in the change log, so `undo` removes the entry it made."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components import onboarding
from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .const import DISCOVERERS, DISCOVERY_SOURCES, GUARDED_PLATFORMS
from . import net as N
from .helpers import HELPERS
from .house import _record
from .store import Store

SECRET_RX = re.compile(r"pass|pin|code|token|key|secret|auth", re.IGNORECASE)
# Where a step that needs a person goes. Never to the chat's text, and nobody is sent looking for a settings page when a
# tool can put the screen in front of them. The last sentence is for an agent that has no such tool.
SCREEN = ("That part is a person's, on a setup screen. If you have a tool that shows one, use it (Console's `connect`, with what = "
          "{who}: it puts the question in the chat). If you don't, {who} is waiting in Home Assistant's own list of discovered devices "
          "(Settings → Devices & services).")


def _flows(hass: HomeAssistant) -> list[dict[str, Any]]:
    return [f for f in hass.config_entries.flow.async_progress() if f.get("context", {}).get("source") in DISCOVERY_SOURCES]


def _step(hass: HomeAssistant, flow_id: str) -> dict[str, Any] | None:
    """The step the flow is showing now (type, schema, placeholders), as Home Assistant's own
    frontend sees it, read without running the step again."""
    flow = getattr(hass.config_entries.flow, "_progress", {}).get(flow_id)
    return getattr(flow, "cur_step", None)


TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _kind(v: Any) -> str:
    if v in TYPES:
        return TYPES[v]
    if sel := getattr(v, "selector_type", None):  # Home Assistant's selectors
        return str(sel)
    if hasattr(v, "container"):  # vol.In
        return "choice"
    return type(v).__name__.lower()


def _fields(schema: Any) -> list[dict[str, Any]]:
    """Each field the form asks for: its name, a plain type, and whether it looks like a secret."""
    out = []
    for key, v in (getattr(schema, "schema", None) or {}).items():
        name = str(getattr(key, "schema", key))
        out.append({"name": name, "type": _kind(v), **({"secret": True} if SECRET_RX.search(name) else {})})
    return out


def needs(step: dict[str, Any] | None) -> dict[str, Any]:
    """What the current step wants: confirm (nothing but a yes), fields, sign_in, choice, waiting or unknown."""
    if not step:
        return {"kind": "unknown"}
    kind = step.get("type")
    if kind is FlowResultType.FORM:
        fields = _fields(step.get("data_schema"))
        if not fields:
            return {"kind": "confirm"}
        return {"kind": "fields", "fields": fields, **({"secret": True} if any(f.get("secret") for f in fields) else {})}
    if kind is FlowResultType.EXTERNAL_STEP:
        return {"kind": "sign_in"}
    if kind is FlowResultType.MENU:
        return {"kind": "choice", "options": list(step.get("menu_options") or [])}
    if kind is FlowResultType.SHOW_PROGRESS:
        return {"kind": "waiting"}
    return {"kind": "unknown"}


async def _integration(hass: HomeAssistant, domain: str) -> tuple[str, list[str]]:
    """The integration's name and which guarded kinds of thing it can make (locks, alarms, doors, heating, valves)."""
    try:
        integ = await async_get_integration(hass, domain)
    except IntegrationNotFound:
        return domain, []
    return integ.name, integ.platforms_exists(GUARDED_PLATFORMS)


async def _row(hass: HomeAssistant, f: dict[str, Any]) -> dict[str, Any]:
    step = _step(hass, f["flow_id"])
    name, guarded = await _integration(hass, f["handler"])
    shown = {**(f.get("context", {}).get("title_placeholders") or {}), **((step or {}).get("description_placeholders") or {})}
    row = {"flow_id": f["flow_id"], "integration": f["handler"], "integration_name": name,
           "device": {k: str(v) for k, v in shown.items() if v is not None}, "source": f["context"]["source"],
           "step": (step or {}).get("step_id"), "needs": needs(step)}
    if guarded:
        row["guarded"] = guarded
    return row


async def _search(hass: HomeAssistant, store: Store, net: N.Net) -> dict[str, Any]:
    """Everything Home Assistant has found, of any brand, after the device helpers put what it missed in the
    same list. Adds nothing."""
    # Until its own first setup is done, Home Assistant adds some discovered devices (WiZ) without asking.
    if not onboarding.async_is_onboarded(hass):
        raise HomeAssistantError("finish Home Assistant's own first setup before searching: until then it can add "
                                 "what's found without asking. Nothing was searched")
    from .diagnose import devices, subnets  # noqa: PLC0415

    flows = hass.config_entries.flow
    subs = await subnets(hass, devices(hass))
    out: dict[str, Any] = {"ok": True, "answered": {}, "new": [], "already_known": 0, "not_listed": []}
    for domain, helper in HELPERS.items():
        try:
            found = await helper.search(hass, net, subs)
        except Exception as exc:  # noqa: BLE001  (an extra: without it, Home Assistant's own list still stands)
            out.setdefault("helpers_failed", []).append({"integration": domain, "reason": type(exc).__name__})
            continue
        if found is None:
            continue
        out["answered"][domain] = len(found)
        # Added or ignored entries, and discoveries already waiting: all are left as they are.
        known = {N.norm_mac(e.unique_id) for e in hass.config_entries.async_entries(domain)}
        known |= {N.norm_mac(f["context"].get("unique_id")) for f in flows.async_progress_by_handler(domain)}
        for mac, data in found.items():
            if mac in known:
                out["already_known"] += 1
                continue
            try:
                res = await flows.async_init(domain, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data=data)
            except Exception as exc:  # noqa: BLE001  (one device's setup failing doesn't stop the search)
                out["not_listed"].append({"integration": domain, "reason": type(exc).__name__})
                continue
            if res.get("type") is FlowResultType.CREATE_ENTRY:  # it should have asked: say so, and make it undoable
                entry = res["result"]
                change = await _record(hass, store, op="add_integration", target=entry.entry_id, before=None,
                                       after={"domain": domain, "title": res.get("title"), "device": {}})
                out["ok"] = False
                out.setdefault("added_without_asking", []).append({"title": res.get("title"), "change_id": change["id"]})
            elif res.get("type") is FlowResultType.ABORT:
                out["not_listed"].append({"integration": domain, "reason": res.get("reason")})
            else:
                out["new"].append(res["flow_id"])
    rows = [await _row(hass, f) for f in _flows(hass)]
    out |= {"discovered": rows, "count": len(rows),
            "finders": {"loaded": [d for d in DISCOVERERS if d in hass.config.components],
                        "not_loaded": [d for d in DISCOVERERS if d not in hass.config.components]}}
    out["note"] = ("discovered is everything waiting, of every brand: Home Assistant looks all the time, so something just "
                   "switched on can take a few minutes. A finder in not_loaded isn't looking; a loaded one may still lack its "
                   "hardware (a Bluetooth radio). Nothing finds every device: for one that's missing, ask its make and model "
                   "(add-a-device). Show the list to the owner before adding any. Another Home Assistant or "
                   "app may already control a device found here, and a search can't tell: ask.")
    return out


async def _accept_many(hass: HomeAssistant, store: Store, a: dict[str, Any]) -> dict[str, Any]:
    ids = list(dict.fromkeys(a.get("flow_ids") or []))
    if not ids:
        raise HomeAssistantError("flow_ids is the exact list the owner approved, from op=list; there is no 'all'")
    if not a.get("confirmed"):
        return {"ok": False, "accepted": False,
                "error": "not accepted: show the owner these devices by name, get their yes to the list, then call again with confirmed=true"}
    results = []
    for flow_id in ids:  # one at a time, so a failure is that device's alone
        try:
            res = await _accept(hass, store, flow_id, confirmed=True, batch=True)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "accepted": False,
                   "error": str(exc) if isinstance(exc, HomeAssistantError) else f"adding it failed ({type(exc).__name__})"}
        results.append({"flow_id": flow_id, **res})
    added = sum(r["accepted"] is True for r in results)
    # Added isn't working: a device on weak Wi-Fi can answer a search and still fail its setup.
    not_working = sum(r["accepted"] is True and not r["loaded"] for r in results)
    return {"ok": added == len(results) and not not_working, "added": added, "added_not_working": not_working, "not_added": len(results) - added, "results": results,
            "next": "tell the owner what was added, what was added but isn't working yet (loaded false: device-diagnosis), and what wasn't; check each is reachable without switching anything"}


async def discovered(hass: HomeAssistant, store: Store, net: N.Net, a: dict[str, Any]) -> dict[str, Any]:
    op = a.get("op") or "list"
    if op == "list":
        rows = [await _row(hass, f) for f in _flows(hass)]
        return {"discovered": rows, "count": len(rows),
                "note": "accept and accept_many only work where needs.kind is confirm, with confirmed=true after the owner's yes. "
                        "Anything else needs a person on a setup screen: a tool that shows one (Console's `connect`, with the "
                        "integration's name) puts it in the chat. Changes nothing."}
    if op == "search":
        return await _search(hass, store, net)
    if op == "accept_many":
        return await _accept_many(hass, store, a)
    if op != "accept":
        raise HomeAssistantError("op is list, search, accept or accept_many")
    return await _accept(hass, store, a.get("flow_id") or "", confirmed=bool(a.get("confirmed")))


async def _accept(hass: HomeAssistant, store: Store, flow_id: str, *, confirmed: bool, batch: bool = False) -> dict[str, Any]:
    """Add one discovered device. In a batch, a guarded one is refused: a yes to a list isn't a yes to a lock."""
    f = next((x for x in _flows(hass) if x["flow_id"] == flow_id), None)
    if f is None:
        raise HomeAssistantError(f"no discovered device with flow_id {flow_id!r}; op=list lists them")
    row = await _row(hass, f)
    who = row["integration_name"]
    if row["needs"]["kind"] != "confirm":
        what = {"fields": "details to fill in", "sign_in": "a sign-in", "choice": "a choice",
                "waiting": "it to finish a step"}.get(row["needs"]["kind"], "a step I can't read")
        return {"ok": False, "accepted": False, "needs": row["needs"], "integration_name": who,
                "error": f"{who} needs {what}, and I never fill in passwords, codes or sign-ins. " + SCREEN.format(who=who)}
    if batch and row.get("guarded"):
        return {"ok": False, "accepted": False, "integration_name": who, "guarded": row["guarded"],
                "error": f"{who} can control {', '.join(row['guarded'])}, so it needs its own yes by name: ask, then use op=accept"}
    if not confirmed:
        why = (f"{who} can control {', '.join(row['guarded'])}: say exactly what it is and get the owner's yes for this device"
               if row.get("guarded") else "say which device this is and get the owner's yes")
        return {"ok": False, "accepted": False, "integration_name": who, "error": f"not accepted: {why}, then call again with confirmed=true"}
    try:
        res = await hass.config_entries.flow.async_configure(flow_id, {})
    except UnknownFlow as exc:
        raise HomeAssistantError("that discovery is gone (added or dismissed meanwhile); op=list again") from exc
    kind = res.get("type")
    if kind is FlowResultType.CREATE_ENTRY:
        entry = res.get("result")
        entry_id = getattr(entry, "entry_id", None)
        change = await _record(hass, store, op="add_integration", target=entry_id, before=None,
                               after={"domain": row["integration"], "title": res.get("title"), "device": row["device"]})
        return {"ok": True, "accepted": True, "added": {"title": res.get("title"), "entry_id": entry_id, "integration": who},
                "loaded": bool(entry and entry.state is ConfigEntryState.LOADED), "change_id": change["id"],
                "next": "name it, put it in its room and test it (add-a-device)",
                "undo": "undo with this change_id removes it from Home Assistant"}
    if kind is FlowResultType.ABORT:
        return {"ok": False, "accepted": False, "aborted": res.get("reason"), "integration_name": who,
                "error": f"Home Assistant stopped adding {who}: {res.get('reason')}"}
    nxt = needs(_step(hass, flow_id) or res)
    return {"ok": False, "accepted": "partly", "integration_name": who, "next_step": res.get("step_id"), "needs": nxt,
            "say": f"{who} has one more step. " + SCREEN.format(who=who)
            if nxt["kind"] != "confirm" else "it asks for another confirm: op=list shows it; ask the owner again"}
