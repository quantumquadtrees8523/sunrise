"""Updates (updates.py): an administrator's agent installs a release HACS manages and restarts Home Assistant,
so a deploy works from anywhere the agent reaches the house. Only HACS's own update entities; a yes first;
the installed version read back; `previous` is the undo."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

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


class _Repository:
    """One repository in a pretend store. `published` is what's on GitHub; the store knows only what it last read."""

    def __init__(self, hass: HomeAssistant, eid: str, published: str) -> None:
        self.hass, self.eid, self.published = hass, eid, published
        self.default, self.asked = False, 0
        self.unreachable, self.repository_object = False, object()
        self.error: Exception | None = None
        self.answers: asyncio.Event | None = None  # GitHub is slow until this is set

    async def update_repository(self, ignore_issues: bool = False, force: bool = False) -> None:
        assert ignore_issues and force  # as the store's own "Update information" asks
        self.asked += 1
        if self.answers:
            await self.answers.wait()
        if self.error:
            raise self.error
        if self.repository_object is None:
            return
        if self.unreachable:  # as the Marketplace's own entity: what it last knew is old news
            self.hass.states.async_set(self.eid, "unavailable", {"friendly_name": self.eid.removeprefix("update.").title()})
            return
        st = self.hass.states.get(self.eid)
        waiting = st.attributes["installed_version"] != self.published
        self.hass.states.async_set(self.eid, "on" if waiting else "off", {**st.attributes, "latest_version": self.published})


def _stale(hass: HomeAssistant, platform: str, **published: str) -> tuple[dict[str, _Repository], list[ServiceCall]]:
    """A store that thinks everything is up to date, while GitHub has newer releases."""
    made: dict[str, _Repository] = {}
    for n, (name, latest) in enumerate(published.items()):
        eid = f"update.{name.lower()}"
        er.async_get(hass).async_get_or_create("update", platform, str(n), suggested_object_id=name.lower())
        hass.states.async_set(eid, "off", {"friendly_name": name, "title": None, "installed_version": "v1.0.0", "latest_version": "v1.0.0"})
        made[str(n)] = _Repository(hass, eid, latest)
    store = SimpleNamespace(repositories=SimpleNamespace(get_by_id=made.get, is_default=lambda i: made[i].default))
    if platform == "hacs":
        hass.data["hacs"] = store
    else:
        entry = MockConfigEntry(domain=platform, state=ConfigEntryState.LOADED)
        entry.runtime_data = store
        entry.add_to_hass(hass)
    installs: list[ServiceCall] = []

    async def install(c: ServiceCall) -> None:
        installs.append(c)
        st = hass.states.get(c.data["entity_id"])
        hass.states.async_set(c.data["entity_id"], "off", {**st.attributes, "installed_version": st.attributes["latest_version"]})

    hass.services.async_register("update", "install", install)
    async_mock_service(hass, "homeassistant", "update_entity")  # as the real one: it never makes the store look
    return {r.eid.removeprefix("update."): r for r in made.values()}, installs


@pytest.mark.parametrize("platform", ["marketplace", "hacs"])
async def test_a_release_published_minutes_ago_is_reported_and_installed(hass: HomeAssistant, platform: str) -> None:
    """The first house, 2026-12-24: the store looks every 48 hours at a repository added by its address, so
    `update` called Console and Sunrise up to date with releases of both out that evening."""
    await setup_integration(hass)
    repositories, installs = _stale(hass, platform, Console="v1.1.0", Sunrise="v1.2.0", Mushroom="v1.3.0")
    repositories["mushroom"].default = True  # on the store's own list, which it reads by itself
    status = (await call(hass, "update")).data
    assert {r["name"]: (r["latest"], r["update_available"]) for r in status["integrations"]} == {
        "Console": ("v1.1.0", True), "Sunrise": ("v1.2.0", True), "Mushroom": ("v1.0.0", False)}
    assert "unchecked" not in status and [repositories[n].asked for n in ("console", "sunrise", "mushroom")] == [1, 1, 0]

    repositories["sunrise"].published = "v1.2.1"  # and one more since: install looks for itself
    done = (await call(hass, "update", {"op": "install", "target": "Sunrise", "confirmed": True, "restart": False})).data
    assert done["ok"] and (done["previous"], done["now"]) == ("v1.0.0", "v1.2.1")
    assert [c.data["entity_id"] for c in installs] == ["update.sunrise"]

    asked = repositories["sunrise"].asked  # a version was picked: nothing to look up
    await call(hass, "update", {"op": "install", "target": "Sunrise", "version": "v1.0.0", "confirmed": True, "restart": False})
    assert repositories["sunrise"].asked == asked


@pytest.mark.parametrize("platform", ["marketplace", "hacs"])
async def test_one_the_store_couldnt_check_is_named_and_never_called_up_to_date(hass: HomeAssistant, platform: str) -> None:
    await setup_integration(hass)
    repositories, installs = _stale(hass, platform, Card="v1.3.0", Console="v1.1.0", Mushroom="v1.4.0", Sunrise="v1.2.0")
    repositories["console"].error = RuntimeError("rate limited")
    repositories["sunrise"].unreachable = True
    repositories["card"].repository_object = None  # HACS, a card, GitHub down since the restart: it raises nothing
    status = (await call(hass, "update")).data
    assert status["unchecked"] == ["Card", "Console", "Sunrise"] and "Card, Console, Sunrise" in status["note"]
    rows = {r["name"]: r for r in status["integrations"]}
    assert rows["Mushroom"]["update_available"] is True  # the others' failures didn't stop it
    for name in status["unchecked"]:
        assert rows[name]["version"] == "v1.0.0" and rows[name]["update_available"] is None

    refused = (await call(hass, "update", {"op": "install", "target": "Console", "confirmed": True})).data
    assert refused["ok"] is False and "couldn't check GitHub for a newer Console" in refused["why"] and not installs

    done = (await call(hass, "update", {"op": "install", "target": "Mushroom", "confirmed": True, "restart": False})).data
    assert done["ok"] and done["now"] == "v1.4.0" and "Console" in done["unchecked"]


async def test_a_slow_github_is_named_in_time_and_left_to_finish(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.sunrise import updates  # noqa: PLC0415

    assert updates.CHECK_WAIT_S + updates.WRITE_WAIT_S < updates.REQUEST_S < 60  # the MCP Server's limit
    monkeypatch.setattr(updates, "CHECK_WAIT_S", 0.05)
    await setup_integration(hass)
    repositories, _ = _stale(hass, "hacs", Console="v1.1.0", Sunrise="v1.2.0")
    slow = repositories["console"].answers = asyncio.Event()
    status = (await call(hass, "update")).data
    assert status["unchecked"] == ["Console"]
    assert {r["name"]: r["update_available"] for r in status["integrations"]} == {"Console": None, "Sunrise": True}
    slow.set()  # not cancelled: what it reads late is there the next time
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("update.console").attributes["latest_version"] == "v1.1.0"


async def test_a_check_with_github_down_doesnt_leave_hacs_stuck(hass: HomeAssistant) -> None:
    """HACS, asked with GitHub down right after a restart, notes the folder as "custom_components/None" and then can't
    check or install that integration until the next restart."""
    await setup_integration(hass)
    repositories, _ = _stale(hass, "hacs", Sunrise="v1.2.0")
    sunrise = repositories["sunrise"]
    sunrise.content = SimpleNamespace(path=SimpleNamespace(remote="custom_components/None"))
    sunrise.error = RuntimeError("No manifest.json file found 'custom_components/None/manifest.json'")
    assert (await call(hass, "update")).data["unchecked"] == ["Sunrise"]
    assert sunrise.content.path.remote == "custom_components"


async def test_one_being_installed_isnt_read_again_meanwhile(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    repositories, _ = _stale(hass, "marketplace", Sunrise="v1.2.0")
    st = hass.states.get("update.sunrise")
    hass.states.async_set("update.sunrise", "on", {**st.attributes, "in_progress": True})
    status = (await call(hass, "update")).data
    assert status["integrations"][0]["installing"] and "unchecked" not in status and repositories["sunrise"].asked == 0
