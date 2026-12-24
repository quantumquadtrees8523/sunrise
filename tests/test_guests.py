"""A guest (guests.py): someone here for a stay. They use the house like a member, a lock too after their yes, and
make routines of their own; the notes aren't theirs, and their routines go when their account does."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from homeassistant.core import HomeAssistant

from custom_components.sunrise import access as A
from custom_components.sunrise.guests import KEY

from .conftest import call
from .test_access import ADMIN_ONLY, _switches
from .test_rules import ISLAND, LAMP, _act, _on, _people, _prompt, _routine, _said, house  # noqa: F401 (a fixture)


@pytest.fixture
async def ram(hass: HomeAssistant, house) -> str:  # noqa: F811
    await _people(hass)
    user = await hass.auth.async_create_user("Ram Doe", group_ids=["system-users"])
    await house.runtime_data.guests.mark(user.id, True)
    return user.id


async def _saved(hass: HomeAssistant, who: str, thing: str, name: str) -> str:
    res = await call(hass, "routine", {"op": "save", "config": _routine(_on(thing), alias=name)}, user_id=who)
    assert res.data["ok"], res.data
    return res.data["id"]


async def _names(hass: HomeAssistant) -> set[str]:
    """The routines people made here (the sample house has some already)."""
    return {r["name"] for r in (await call(hass, "routine", {})).data["routines"] if r["name"].startswith(("Ram", "Robin"))}


async def test_a_guest_uses_the_house_and_unlocks_after_their_yes(hass: HomeAssistant, ram) -> None:
    _switches(hass)
    unlocked = async_mock_service(hass, "lock", "unlock")
    assert await _act(hass, ram, "light.turn_on", LAMP) == {LAMP: "CHECKED"}
    assert await _act(hass, ram, "lock.unlock", "lock.front_door") == {"lock.front_door": "REFUSED"}
    assert unlocked == []
    await _act(hass, ram, "lock.unlock", "lock.front_door", confirmed=True)
    assert len(unlocked) == 1


async def test_a_house_rule_still_keeps_a_lock_from_a_guest(hass: HomeAssistant, house, ram) -> None:  # noqa: F811
    unlocked = async_mock_service(hass, "lock", "unlock")
    alex = next(u.id for u in await hass.auth.async_get_users() if u.name.startswith("Alex"))
    await _said(hass, alex, "Only I unlock the front door", things=["lock.front_door"])
    assert await _act(hass, ram, "lock.unlock", "lock.front_door", confirmed=True) == {"lock.front_door": "ADMIN ONLY"}
    assert unlocked == []


async def test_the_notes_and_the_setup_are_not_a_guests(hass: HomeAssistant, house, ram) -> None:  # noqa: F811
    await call(hass, "memory_write", {"name": "house.md", "text": "The safe is behind the painting", "reason": "r"})
    for tool, args in [*ADMIN_ONLY, ("memory_list", {}), ("memory_read", {"name": "house.md"}), ("usage", {}), ("behavior_log", {}),
                       ("memory_write", {"name": "log.md", "text": "x", "reason": "r"}), ("log_run", {"outcome": "x"})]:
        res = await call(hass, tool, args, user_id=ram)
        assert res.error and "guest" in res.data["error"], (tool, res.data)
    prompt = await _prompt(hass, ram)
    assert "a guest here for a stay" in prompt and "painting" not in prompt and "house.md:" not in prompt


async def test_a_guest_starts_a_routine_from_coming_home(hass: HomeAssistant, ram) -> None:
    hass.states.async_set("person.ram", "not_home", {"user_id": ram})
    config = _routine(_on(LAMP), triggers=[{"trigger": "state", "entity_id": "person.ram", "to": "home"}])
    assert (await call(hass, "routine", {"op": "save", "config": config}, user_id=ram)).data["ok"]


async def test_a_guests_routines_go_with_them_and_only_theirs(hass: HomeAssistant, house, ram) -> None:  # noqa: F811
    robin = next(u.id for u in await hass.auth.async_get_users() if u.name.startswith("Robin"))
    await _saved(hass, ram, LAMP, "Ram comes in")
    await _saved(hass, ram, ISLAND, "Ram cooks")
    await _saved(hass, robin, LAMP, "Robin reads")
    await hass.auth.async_remove_user(await hass.auth.async_get_user(ram))
    await hass.async_block_till_done()
    assert await _names(hass) == {"Robin reads"}
    assert house.runtime_data.store.get(KEY) == []
    last = (await call(hass, "changes", {})).data["changes"][0]
    assert last["by"] == "the end of a guest's stay"
    assert (await call(hass, "undo", {"change_id": last["change_id"]})).data["ok"]  # an administrator can have one back
    assert len(await _names(hass)) == 2


async def test_a_guest_who_left_while_the_box_was_off_is_tidied_at_the_next_start(hass: HomeAssistant, house, ram) -> None:  # noqa: F811
    await _saved(hass, ram, LAMP, "Ram comes in")
    assert await hass.config_entries.async_unload(house.entry_id)
    await hass.auth.async_remove_user(await hass.auth.async_get_user(ram))
    assert await hass.config_entries.async_setup(house.entry_id)
    await hass.async_block_till_done()
    assert await _names(hass) == set()


async def test_a_guest_stays_one_after_a_restart_and_keeps_routines_when_they_move_in(hass: HomeAssistant, house, ram) -> None:  # noqa: F811
    await _saved(hass, ram, LAMP, "Ram comes in")
    assert await hass.config_entries.async_reload(house.entry_id)
    assert hass.data[A.GUESTS] == {ram}
    await house.runtime_data.guests.mark(ram, False)
    assert "a member of the household" in await _prompt(hass, ram)
    await hass.auth.async_remove_user(await hass.auth.async_get_user(ram))
    await hass.async_block_till_done()
    assert await _names(hass) == {"Ram comes in"}
