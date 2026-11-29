"""usage reads Home Assistant's recorded history: how often, at what hours and by whom."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant

from .conftest import call, setup_integration


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder must start before hass (the default fixture would set hass up first)."""
    yield


async def test_usage_reads_history_by_hour_and_who(hass: HomeAssistant, hass_admin_user) -> None:
    from homeassistant.core import Context
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    await setup_integration(hass)
    person = Context(user_id=hass_admin_user.id)
    for state in ("on", "off", "on", "off", "on"):
        hass.states.async_set("light.porch", state, {"friendly_name": "Porch"}, context=person)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    res = await call(hass, "usage", {"days": 3})
    porch = next(t for t in res.data["things"] if t["id"] == "light.porch")
    assert porch["turned_on"] == 3 and porch["days_used"] == 1 and porch["changes"] >= 5
    assert porch["by"] == {"person": 5}  # every change, on and off, was a person in the app


async def test_a_member_sees_the_usage_of_exposed_things_only(hass: HomeAssistant, hass_admin_user) -> None:
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
    from homeassistant.core import Context
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    entry = await setup_integration(hass)
    kelsey = await hass.auth.async_create_user("Kelsey", group_ids=["system-users"])
    for eid in ("light.porch", "light.den_lamp"):
        for state in ("on", "off", "on"):
            hass.states.async_set(eid, state, {"friendly_name": eid}, context=Context(user_id=hass_admin_user.id))
            await hass.async_block_till_done()
    async_expose_entity(hass, "conversation", "light.den_lamp", False)
    hand = entry.runtime_data.hand.data
    for thing in ("light.porch", "light.den_lamp"):
        hand["overruled"].append({"at": 1, "thing": thing, "kept": "on", "routine": "automation.x", "name": "x", "after_min": 3})
        hand["adapted"].append({"at": 1, "routine": "automation.x", "name": "x", "thing": thing})
    await async_wait_recording_done(hass)
    admin = (await call(hass, "usage", {"days": 3}, hass_admin_user.id)).data
    hers = (await call(hass, "usage", {"days": 3}, kelsey.id)).data
    assert {"light.porch", "light.den_lamp"} <= {t["id"] for t in admin["things"]}
    assert "light.porch" in {t["id"] for t in hers["things"]} and "light.den_lamp" not in {t["id"] for t in hers["things"]}
    for key in ("overruled", "adapted"):
        assert {r["thing"] for r in admin[key]} == {"light.porch", "light.den_lamp"}
        assert {r["thing"] for r in hers[key]} == {"light.porch"}
