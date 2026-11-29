"""Updates (updates.py): an administrator's agent installs a release HACS manages and restarts Home Assistant,
so a deploy works from anywhere the agent reaches the house. Only HACS's own update entities; a yes first;
the installed version read back; `previous` is the undo."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service

from .conftest import SPEAKER, call, setup_integration

SUNRISE = "update.sunrise_update"


def _hacs(hass: HomeAssistant, installed: str = "0.4.0", latest: str = "0.6.0") -> list[ServiceCall]:
    er.async_get(hass).async_get_or_create("update", "hacs", "123", suggested_object_id="sunrise_update")
    er.async_get(hass).async_get_or_create("update", "other", "x", suggested_object_id="firmware_update")

    def show(version: str) -> None:
        hass.states.async_set(SUNRISE, "on" if version != latest else "off",
                              {"title": "Sunrise", "installed_version": version, "latest_version": latest, "in_progress": False})

    show(installed)
    hass.states.async_set("update.firmware_update", "on", {"title": "Firmware", "installed_version": "1", "latest_version": "2"})
    calls: list[ServiceCall] = []

    async def install(c: ServiceCall) -> None:
        calls.append(c)
        show(c.data.get("version") or latest)

    hass.services.async_register("update", "install", install)
    async_mock_service(hass, "homeassistant", "update_entity")
    return calls


async def test_status_then_install_with_a_yes_reads_back_and_restarts(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    installs = _hacs(hass)
    restarts = async_mock_service(hass, "homeassistant", "restart")
    status = (await call(hass, "update")).data
    assert [r["name"] for r in status["integrations"]] == ["Sunrise"]  # only what HACS manages
    assert status["integrations"][0] | {} == {**status["integrations"][0], "version": "0.4.0", "latest": "0.6.0", "update_available": True}

    asked = (await call(hass, "update", {"op": "install", "target": "Sunrise"})).data
    assert asked["installed"] is False and "confirmed=true" in asked["why"] and not installs

    done = (await call(hass, "update", {"op": "install", "target": "sunrise", "confirmed": True})).data
    assert done["ok"] and (done["previous"], done["now"]) == ("0.4.0", "0.6.0") and done["restarting"]
    assert "version='0.4.0'" in done["next"]
    assert not restarts  # not before the answer is out
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert len(restarts) == 1

    back = (await call(hass, "update", {"op": "install", "target": "Sunrise", "version": "v0.4.0", "confirmed": True,
                                         "restart": False})).data
    assert back["ok"] and back["now"] == "0.4.0" and installs[-1].data["version"] == "0.4.0" and not back["restarting"]


async def test_only_hacs_integrations_and_only_a_signed_in_administrator(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    _hacs(hass)
    assert "HACS manages: Sunrise" in (await call(hass, "update", {"op": "install", "target": "Firmware", "confirmed": True})).data["error"]
    spoken = (await call(hass, "update", {"op": "install", "target": "Sunrise", "confirmed": True}, user_id=SPEAKER)).data
    assert "administrator" in spoken["error"]
    user = await hass.auth.async_create_user("Member")
    assert "administrator" in (await call(hass, "update", {"op": "install", "target": "Sunrise", "confirmed": True},
                                          user_id=user.id)).data["error"]


async def test_a_version_that_doesnt_show_up_is_not_called_installed(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    _hacs(hass)

    async def broken(c: ServiceCall) -> None:
        return None  # HACS "finished" but nothing changed

    hass.services.async_register("update", "install", broken)
    restarts = async_mock_service(hass, "homeassistant", "restart")
    res = (await call(hass, "update", {"op": "install", "target": "Sunrise", "confirmed": True})).data
    assert res["installed"] is False and "reads 0.4.0, not 0.6.0" in res["why"]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert not restarts


async def test_the_marketplace_s_updates_are_found_too(hass: HomeAssistant) -> None:
    """Home Assistant 2026.11 made HACS its own Marketplace: its update entities are the Marketplace's, with no
    title. Found on the first house, 2026-11-29: `update` said HACS manages nothing with two updates waiting."""
    from custom_components.sunrise import updates  # noqa: PLC0415

    er.async_get(hass).async_get_or_create("update", "marketplace", "sunrise", suggested_object_id="sunrise_update")
    hass.states.async_set(SUNRISE, "on", {"friendly_name": "Sunrise", "title": None, "installed_version": "v0.6.0", "latest_version": "v0.7.0"})
    assert updates._hacs_updates(hass) == [SUNRISE]  # noqa: SLF001
    assert updates._find(hass, "sunrise") == SUNRISE  # noqa: SLF001
