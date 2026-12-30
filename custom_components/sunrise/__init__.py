"""Sunrise: agent skills for Home Assistant, plus the tools an agent needs to use them well.

Setting up the entry copies the built-in skills into <config>/sunrise/skills/ (a person's
edited copy is never replaced), keeps the agent's memory files in <config>/sunrise/memory/
(shown as sensor.sunrise_memory), keeps both in a local git repository at <config>/sunrise/ (one
commit per change, no remote) and registers the "Sunrise" LLM API, which Home Assistant's
MCP Server serves to any agent at /api/mcp/sunrise. No token, no account, no internet.
"""

from __future__ import annotations

from pathlib import Path

from datetime import timedelta

from homeassistant.auth import EVENT_USER_REMOVED
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import llm
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started

from .api import SunriseAPI, Runtime, vault_here
from .const import DATA_FOLDER, SHIPPED_SKILLS, VERSION
from .follow import Follow
from .guests import Guests, shared
from .hand import Hand
from .house import USAGE_DOMAINS, UsageTally
from .listening import Heard, hears
from .rules import Rules
from .store import BehaviorError, Store
from .watch import Watch

PLATFORMS = ["sensor"]

type SunriseEntry = ConfigEntry[Runtime]


async def async_setup_entry(hass: HomeAssistant, entry: SunriseEntry) -> bool:
    store = Store(Path(hass.config.path(DATA_FOLDER)))
    try:
        await hass.async_add_executor_job(store.install_shipped, Path(__file__).parent / SHIPPED_SKILLS, VERSION)
    except BehaviorError as exc:  # no git program on this machine (a hand-made install): say so plainly
        raise ConfigEntryError(str(exc)) from exc
    rt = Runtime(store=store, options=dict(entry.options), rules=Rules(hass, store), guests=Guests(hass, store))
    await hass.async_add_executor_job(rt.rules.load)
    await hass.async_add_executor_job(rt.guests.load)
    shared(hass, rt.guests)
    entry.runtime_data = rt
    entry.async_on_unload(llm.async_register_api(hass, SunriseAPI(hass, rt)))

    async def options_changed(_hass: HomeAssistant, changed: SunriseEntry) -> None:
        rt.options = dict(changed.options)  # read on every tool call: no reload needed
        await rt.follow.set_up()

    entry.async_on_unload(entry.add_update_listener(options_changed))

    rt.tally = tally = UsageTally(store)
    await hass.async_add_executor_job(tally.load)
    rt.heard = heard = Heard(store)
    await hass.async_add_executor_job(heard.load)
    rt.hand = hand = Hand(hass, store)
    await hass.async_add_executor_job(hand.load)
    rt.watch = watch = Watch(hass, store)
    await hass.async_add_executor_job(watch.load)
    rt.follow = follow = Follow(hass, store, hand, rt.rules, lambda: rt.options)
    await hass.async_add_executor_job(follow.load)

    async def started(_=None) -> None:
        await follow.set_up()
        store.vault = await vault_here(hass)  # by now whatever keeps the house's keys has loaded

    entry.async_on_unload(async_at_started(hass, started))  # once the sensors and lights are there

    @callback
    def counted(event: Event) -> None:
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None or (old is not None and old.state == new.state):
            return
        hand.seen(new.context)
        watch.change(new, old)  # watch.py: what stopped answering
        if hears(new) and old is not None and old.state not in ("unavailable", "unknown"):
            heard.sensor(new)  # listening.py: what a routine could start from
        if new.domain not in USAGE_DOMAINS:
            return
        if new.state in ("unavailable", "unknown") or (old is not None and old.state in ("unavailable", "unknown")):
            return
        automated = hand.automated(new.context)
        tally.add(new.entity_id, new.state, new.context, new.last_changed, automated)
        if not automated and new.context.id not in hand.ours:  # what Sunrise switched itself is nobody's habit
            heard.change(new.entity_id, new.state, new.context, new.last_changed)
        hand.change(new)  # hand.py: a person's change outranks a routine's for a while

    entry.async_on_unload(hass.bus.async_listen(EVENT_STATE_CHANGED, counted))
    entry.async_on_unload(hass.bus.async_listen("automation_triggered", hand.triggered))

    async def guest_gone(_=None) -> None:
        await rt.guests.tidy()

    entry.async_on_unload(hass.bus.async_listen(EVENT_USER_REMOVED, guest_gone))
    entry.async_on_unload(async_at_started(hass, guest_gone))  # whoever left while the box was off

    async def save(_now) -> None:
        await hass.async_add_executor_job(tally.save)
        await hass.async_add_executor_job(heard.save)
        await hass.async_add_executor_job(hand.save)
        await hass.async_add_executor_job(watch.save)
        await follow.save()

    async def look(now) -> None:
        if watch.down:  # reads the house's notes at most every ten minutes, off the event loop
            await hass.async_add_executor_job(watch._off_on_purpose, "", now.timestamp())  # noqa: SLF001
            watch.check(now.timestamp())

    entry.async_on_unload(async_track_time_interval(hass, save, timedelta(minutes=10)))
    entry.async_on_unload(async_track_time_interval(hass, look, timedelta(minutes=1)))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SunriseEntry) -> bool:
    if entry.runtime_data.tally:
        await hass.async_add_executor_job(entry.runtime_data.tally.save)
    if entry.runtime_data.heard:
        await hass.async_add_executor_job(entry.runtime_data.heard.save)
    if entry.runtime_data.hand:
        await hass.async_add_executor_job(entry.runtime_data.hand.save)
    if entry.runtime_data.watch:
        await hass.async_add_executor_job(entry.runtime_data.watch.save)
    if entry.runtime_data.follow:
        await entry.runtime_data.follow.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
