"""Updates: install a release of an integration HACS manages (Sunrise, Console, any other HACS one), from
any agent an administrator has connected, then restart Home Assistant so it loads. Owner, 2026-11-28:
"build a way to facilitate deploys from the cloud".

Uses HACS's own update entities (`update.<name>_update`, platform hacs; from Home Assistant 2026.11 the
Marketplace's, platform marketplace): HACS downloads the release from
GitHub, so Sunrise itself still makes no internet calls. Nothing else is installable here: only an update
entity HACS made. Undo is the same call with the version it reports as `previous`."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

# Who makes the update entities: HACS, and from Home Assistant 2026.11 the Marketplace it became.
STORES = ("hacs", "marketplace")
INSTALL_WAIT_S = 45.0  # the MCP Server ends a request at 60 s
RESTART_AFTER_S = 3.0  # so the answer reaches the agent before Home Assistant goes down


def _hacs_updates(hass: HomeAssistant) -> list[str]:
    return sorted(e.entity_id for e in er.async_get(hass).entities.values() if e.platform in STORES and e.domain == "update")


def _row(hass: HomeAssistant, eid: str) -> dict[str, Any]:
    st = hass.states.get(eid)
    a = st.attributes if st else {}
    return {"id": eid, "name": a.get("title") or (st.name if st else eid), "version": a.get("installed_version"),
            "latest": a.get("latest_version"), "update_available": bool(st and st.state == "on"),
            "installing": bool(a.get("in_progress")), "release": a.get("release_url")}


def _find(hass: HomeAssistant, target: str) -> str:
    ids = _hacs_updates(hass)
    want = (target or "").strip().lower()
    for eid in ids:
        row = _row(hass, eid)
        if want in (eid, str(row["name"]).lower(), eid.removeprefix("update.").removesuffix("_update")):
            return eid
    names = [_row(hass, e)["name"] for e in ids]
    raise HomeAssistantError(f"no HACS integration {target!r} here; HACS manages: {', '.join(names) or 'nothing (is HACS installed?)'}")


async def updates(hass: HomeAssistant, a: dict[str, Any]) -> dict[str, Any]:
    op = a.get("op") or "status"
    if op == "status":
        ids = _hacs_updates(hass)
        if ids:
            await hass.services.async_call("homeassistant", "update_entity", {"entity_id": ids}, blocking=True)
        return {"integrations": [_row(hass, e) for e in ids],
                **({} if ids else {"note": "HACS isn't installed, or manages nothing: nothing can be updated from here"})}
    if op != "install":
        raise HomeAssistantError("op is status or install")
    eid = _find(hass, a.get("target") or "")
    before = _row(hass, eid)
    version = (a.get("version") or "").strip() or None
    if not a.get("confirmed"):
        return {"ok": False, "installed": False, **before,
                "why": f"installing {before['name']} {version or before['latest']} restarts Home Assistant; do it only after "
                       "the person says yes to exactly this (confirmed=true)"}
    if version is None and not before["update_available"]:
        return {"ok": True, "installed": False, **before, "note": "already on the latest release HACS knows; pass version to pick one"}
    data = {"entity_id": eid, **({"version": version.removeprefix("v") if version[0] == "v" else version} if version else {})}
    try:
        async with asyncio.timeout(a.get("wait_s") or INSTALL_WAIT_S):
            await hass.services.async_call("update", "install", data, blocking=True, context=Context())
    except TimeoutError:
        return {"ok": False, "installed": False, "still_installing": True, **_row(hass, eid),
                "say": "HACS is still installing it. Call op=status in a minute; restart only once version matches."}
    except (HomeAssistantError, ValueError) as exc:
        return {"ok": False, "installed": False, "why": f"HACS refused: {str(exc)[:300]}", **_row(hass, eid)}
    after = _row(hass, eid)
    wanted = data.get("version") or before["latest"]
    if not after["version"] or (wanted and str(after["version"]).removeprefix("v") != str(wanted).removeprefix("v")):
        return {"ok": False, "installed": False, **after, "why": f"HACS finished, but it reads {after['version']}, not {wanted}"}
    restart = a.get("restart", True)
    if restart:
        hass.loop.call_later(RESTART_AFTER_S, lambda: hass.async_create_task(
            hass.services.async_call("homeassistant", "restart", {}, context=Context())))
    return {"ok": True, "installed": True, "name": after["name"], "previous": before["version"], "now": after["version"],
            "restarting": bool(restart),
            "next": ("Home Assistant restarts in a few seconds and is back in a minute or two; then call op=status and check "
                     "`version`. " if restart else "Restart Home Assistant for it to load. ") +
                    f"To go back: op=install target={after['name']!r} version={before['version']!r} confirmed=true."}
