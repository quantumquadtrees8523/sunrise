"""Updates: install a release of an integration HACS manages (Sunrise, Console, any other HACS one), from
any agent an administrator has connected, then restart Home Assistant so it loads. Owner, 2026-11-28:
"build a way to facilitate deploys from the cloud".

Uses HACS's own update entities (`update.<name>_update`, platform hacs; from Home Assistant 2026.11 the
Marketplace's, platform marketplace): HACS downloads the release from
GitHub, so Sunrise itself still makes no internet calls. Nothing else is installable here: only an update
entity HACS made. Undo is the same call with the version it reports as `previous`.

Before it says what's latest it has the store ask GitHub (`_refresh`), so a release published minutes ago is
seen; one the store couldn't ask about is named, never called up to date."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

# Who makes the update entities: HACS, and from Home Assistant 2026.11 the Marketplace it became.
STORES = ("hacs", "marketplace")
REQUEST_S = 55.0  # the MCP Server ends a request at 60 s
CHECK_WAIT_S = 15.0  # the store asking GitHub, all of them together
WRITE_WAIT_S = 5.0  # its entities writing down what it found
INSTALL_WAIT_S = 45.0  # or what's left of the request, when that's less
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


def _store(hass: HomeAssistant, platform: str) -> Any:
    """The store itself: the Marketplace keeps it on its config entry, HACS in hass.data."""
    entry = next(iter(hass.config_entries.async_loaded_entries(platform)), None)
    return getattr(entry, "runtime_data", None) or hass.data.get(platform)


async def _ask(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """Have the store read one repository from GitHub now. False: it couldn't."""
    repository = None
    try:
        repositories = _store(hass, entry.platform).repositories
        if repositories.is_default(entry.unique_id):
            return True  # on the store's own list, which it reads by itself every few hours
        repository = repositories.get_by_id(entry.unique_id)
        await repository.update_repository(ignore_issues=True, force=True)
        # When GitHub doesn't answer, the Marketplace says so here. HACS has no such flag: it raises, except for a
        # card or theme it hasn't read since Home Assistant started, which it leaves unread without a word.
        return not getattr(repository, "unreachable", False) and getattr(repository, "repository_object", True) is not None
    except Exception as exc:  # noqa: BLE001 - the store's own code: whatever it raises, the others are still checked
        _LOGGER.warning("%s couldn't be checked for a newer release (%s)", entry.entity_id, type(exc).__name__)
        return False
    finally:
        # Asked with GitHub down before its first read since a restart, HACS notes the integration's folder as "None"
        # and can't check or install it until the next restart. Back to what it starts with, so it looks again.
        path = getattr(getattr(repository, "content", None), "path", None)
        if getattr(path, "remote", None) == "custom_components/None":
            path.remote = "custom_components"


async def _refresh(hass: HomeAssistant, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Have the store ask GitHub about each one now, as "Update information" in its own menu does. By itself it asks
    every 48 hours about a repository someone added by its address (Console and Sunrise are), and
    `homeassistant.update_entity` never makes it ask: its entities' `async_update` does nothing.

    Returns those it couldn't ask about, each as it read before (the Marketplace blanks it), with "no update" left
    open."""
    reg, known = er.async_get(hass), {eid: _row(hass, eid) for eid in ids}
    # Not one being installed now: reading it again would move the version under the install.
    asked = {eid: hass.async_create_background_task(_ask(hass, reg.async_get(eid)), f"sunrise check {eid}")
             for eid, row in known.items() if not row["installing"]}
    if asked:
        # A slow one is left to finish by itself, not cancelled: HACS takes a cancelled read for "has no releases".
        await asyncio.wait(asked.values(), timeout=CHECK_WAIT_S)
    if ids:
        try:
            async with asyncio.timeout(WRITE_WAIT_S):  # it waits for an install that's running
                await hass.services.async_call("homeassistant", "update_entity", {"entity_id": ids}, blocking=True)
        except (HomeAssistantError, TimeoutError):
            pass
    return {eid: {**known[eid], "update_available": known[eid]["update_available"] or None}
            for eid, task in asked.items() if not (task.done() and task.result())}


def _unchecked(missed: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not missed:
        return {}
    names = [str(row["name"]) for row in missed.values()]
    return {"unchecked": names, "note": f"couldn't check GitHub for a newer release of {', '.join(names)}: say so, don't call "
                                        "it up to date. Try again in a few minutes."}


async def updates(hass: HomeAssistant, a: dict[str, Any]) -> dict[str, Any]:
    op = a.get("op") or "status"
    if op == "status":
        ids = _hacs_updates(hass)
        if not ids:
            return {"integrations": [], "note": "HACS isn't installed, or manages nothing: nothing can be updated from here"}
        missed = await _refresh(hass, ids)
        return {"integrations": [missed.get(e) or _row(hass, e) for e in ids], **_unchecked(missed)}
    if op != "install":
        raise HomeAssistantError("op is status or install")
    started = hass.loop.time()
    eid = _find(hass, a.get("target") or "")
    version = (a.get("version") or "").strip() or None
    missed = await _refresh(hass, _hacs_updates(hass)) if version is None else {}
    unchecked = _unchecked(missed)
    before = _row(hass, eid)
    if eid in missed and not before["update_available"]:
        return {"ok": False, "installed": False, **missed[eid], **unchecked,
                "why": f"couldn't check GitHub for a newer {missed[eid]['name']}, so nothing was installed. Try again in a "
                       "few minutes, or pass version to pick one"}
    if not a.get("confirmed"):
        return {"ok": False, "installed": False, **before, **unchecked,
                "why": f"installing {before['name']} {version or before['latest']} restarts Home Assistant; do it only after "
                       "the person says yes to exactly this (confirmed=true)"}
    if version is None and not before["update_available"]:
        return {"ok": True, "installed": False, **before, **unchecked,
                "say": f"{before['name']} is already on its latest release; pass version to pick one"}
    data = {"entity_id": eid, **({"version": version.removeprefix("v") if version[0] == "v" else version} if version else {})}
    try:
        async with asyncio.timeout(a.get("wait_s") or min(INSTALL_WAIT_S, started + REQUEST_S - hass.loop.time())):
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
            "restarting": bool(restart), **unchecked,
            "next": ("Home Assistant restarts in a few seconds and is back in a minute or two; then call op=status and check "
                     "`version`. " if restart else "Restart Home Assistant for it to load. ") +
                    f"To go back: op=install target={after['name']!r} version={before['version']!r} confirmed=true."}
