"""Watch (watch.py): the house notices, at home and with no model, what stopped answering. A thing gone for
ten minutes is said once on Home Assistant's bus, and again when it's back. Blips, things that come and go
by themselves, things the house's notes say are off on purpose and things that were never answering are left
out; several dropping together are one problem, the network."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sunrise import routines, watch as W

from .conftest import setup_integration


def _events(hass: HomeAssistant) -> list[tuple[str, dict]]:
    got: list[tuple[str, dict]] = []
    hass.bus.async_listen(W.PROBLEM, lambda e: got.append(("problem", dict(e.data))))
    hass.bus.async_listen(W.CLEARED, lambda e: got.append(("cleared", dict(e.data))))
    return got


def _device(hass: HomeAssistant, name: str, entity_id: str, room: str | None = None) -> str:
    """A device with one entity, answering."""
    source = MockConfigEntry(domain="test", title=name)
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=source.entry_id, identifiers={("test", name)}, name=name)
    if room:
        areas = ar.async_get(hass)
        area = areas.async_get_area_by_name(room) or areas.async_create(room)
        dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    domain, object_id = entity_id.split(".")
    er.async_get(hass).async_get_or_create(domain, "test", object_id, suggested_object_id=object_id, device_id=device.id)
    hass.states.async_set(entity_id, "on" if domain == "light" else "locked", {"friendly_name": name})
    return f"device_{device.id}"


async def _drop(hass: HomeAssistant, entity_id: str) -> None:
    hass.states.async_set(entity_id, "unavailable", hass.states.get(entity_id).attributes)
    await hass.async_block_till_done()


async def _back(hass: HomeAssistant, entity_id: str) -> None:
    hass.states.async_set(entity_id, "on", hass.states.get(entity_id).attributes)
    await hass.async_block_till_done()


async def test_a_thing_gone_ten_minutes_is_said_once_and_again_when_it_is_back(hass: HomeAssistant) -> None:
    entry = await setup_integration(hass)
    watch, events = entry.runtime_data.watch, _events(hass)
    key = _device(hass, "Hall lamp", "light.hall", "Hall")
    await hass.async_block_till_done()
    await _drop(hass, "light.hall")
    now = dt_util.utcnow().timestamp()
    assert watch.check(now + 60) == [] and events == []  # a blip so far
    [problem] = watch.check(now + W.DOWN_AFTER_S + 1)
    await hass.async_block_till_done()
    assert problem == {"id": key, "kind": "device", "count": 1, "minutes": 10, "name": "Hall lamp", "area": "Hall",
                       "entities": ["light.hall"], "guarded": False}
    assert watch.check(now + W.DOWN_AFTER_S + 120) == [] and len(events) == 1  # said once
    assert watch.problems() == [{"id": key, "things": ["Hall lamp"]}]
    await _back(hass, "light.hall")
    assert events[-1] == ("cleared", {"id": key}) and watch.problems() == []


async def test_a_blip_a_thing_never_answering_and_one_off_on_purpose_are_left_alone(hass: HomeAssistant) -> None:
    entry = await setup_integration(hass)
    watch, events = entry.runtime_data.watch, _events(hass)
    _device(hass, "Hall lamp", "light.hall")
    _device(hass, "Spare speaker", "light.spare")
    hass.states.async_set("light.never", "unavailable", {"friendly_name": "Never there"})  # unavailable from the start
    await hass.async_block_till_done()
    now = dt_util.utcnow().timestamp()
    await _drop(hass, "light.hall")
    await _back(hass, "light.hall")  # back within the ten minutes
    await hass.async_add_executor_job(
        lambda: entry.runtime_data.store.memory_write("house.md", "# House\n- Off on purpose: the Spare speaker (unplugged by the owner).\n", reason="test")
    )
    await _drop(hass, "light.spare")
    assert watch.check(now + W.DOWN_AFTER_S + 5) == [] and events == []


async def test_a_thing_that_comes_and_goes_by_itself_is_only_raised_after_a_day(hass: HomeAssistant) -> None:
    """A lamp on a wall switch drops every night and is back every morning: that isn't news."""
    entry = await setup_integration(hass)
    watch = entry.runtime_data.watch
    key = _device(hass, "Bedside lamp", "light.bedside")
    await hass.async_block_till_done()
    now = dt_util.utcnow().timestamp()
    watch.back[key] = [round(now - d * 86400) for d in (1, 2, 3)]
    await _drop(hass, "light.bedside")
    assert watch.check(now + W.DOWN_AFTER_S + 5) == []
    assert [p["name"] for p in watch.check(now + W.LONG_S + 5)] == ["Bedside lamp"]


async def test_several_dropping_together_are_one_problem_the_network_and_a_lock_is_marked(hass: HomeAssistant) -> None:
    entry = await setup_integration(hass)
    watch, events = entry.runtime_data.watch, _events(hass)
    for n in (1, 2, 3):
        _device(hass, f"Office light {n}", f"light.office_{n}")
    lock = _device(hass, "Side door lock", "lock.side_door")
    await hass.async_block_till_done()
    now = dt_util.utcnow().timestamp()
    for n in (1, 2, 3):
        await _drop(hass, f"light.office_{n}")
    [network] = watch.check(now + W.DOWN_AFTER_S + 5)
    assert network["kind"] == "network" and network["count"] == 3 and network["name"] == "Office light 1, Office light 2 and Office light 3"
    await _back(hass, "light.office_1")
    assert events[-1][0] == "problem"  # one of three back: not yet
    await _back(hass, "light.office_2")
    await hass.async_block_till_done()
    assert events[-1] == ("cleared", {"id": network["id"]})  # most of them are back: the network is

    hass.states.async_set("lock.side_door", "unavailable", hass.states.get("lock.side_door").attributes)
    await hass.async_block_till_done()
    raised = watch.check(dt_util.utcnow().timestamp() + W.DOWN_AFTER_S + 5)
    assert [p["name"] for p in raised] == ["Office light 3", "Side door lock"]  # the one still gone is now its own problem
    assert raised[1]["id"] == lock and raised[1]["guarded"] is True and raised[0]["guarded"] is False  # nobody fixes a lock unasked


async def test_what_a_suggestion_brings_together(hass: HomeAssistant) -> None:
    lamp = {"action": "light.turn_on", "target": {"entity_id": "light.porch"}}
    clock = [{"trigger": "time", "at": "18:00:00"}]
    assert routines.brings_together(hass, {"triggers": clock, "actions": [lamp]}) == 1  # one lamp on a timer
    assert routines.brings_together(hass, {"triggers": [{"trigger": "sun", "event": "sunset"}], "actions": [lamp]}) == 2
    door = [{"trigger": "state", "entity_id": "binary_sensor.front_door", "to": "on"}]
    assert routines.brings_together(hass, {"triggers": door, "actions": [lamp]}) == 2
    both = {"action": "light.turn_off", "target": {"entity_id": ["light.porch", "light.hall"]}}
    assert routines.brings_together(hass, {"triggers": clock, "actions": [both]}) == 2
    room = {"action": "light.turn_off", "target": {"area_id": "kitchen"}}
    assert routines.brings_together(hass, {"triggers": clock, "actions": [room]}) == 2
    scene = {"action": "scene.turn_on", "target": {"entity_id": "scene.movie_night"}}
    assert routines.brings_together(hass, {"triggers": clock, "actions": [scene]}) == 2
