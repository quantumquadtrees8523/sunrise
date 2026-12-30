"""`discovered`: Home Assistant's Discovered list, read and (for a plain confirm only) accepted, with undo.
Real config flows of stand-in integrations, started the way discovery starts them."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, mock_config_flow, mock_integration, mock_platform

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.sunrise import net as N

from .conftest import call, setup_integration


class ConfirmFlow(config_entries.ConfigFlow):
    """Found on the network; asks only "add it?"."""

    async def _found(self, info):
        self.context["title_placeholders"] = {"name": info.get("name", "Porch Bulb")}
        return await self.async_step_confirm()

    async_step_zeroconf = async_step_dhcp = async_step_user = _found

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title=self.context["title_placeholders"]["name"], data={})
        return self.async_show_form(step_id="confirm", description_placeholders={"model": "A19"})


class PinFlow(config_entries.ConfigFlow):
    async def async_step_homekit(self, info):
        self.context["title_placeholders"] = {"name": "Front Door"}
        return await self.async_step_pair()

    async def async_step_pair(self, user_input=None):
        return self.async_show_form(step_id="pair", data_schema=vol.Schema({vol.Required("pairing_code"): str}))


class SignInFlow(config_entries.ConfigFlow):
    async def async_step_ssdp(self, info):
        return await self.async_step_auth()

    async def async_step_auth(self, user_input=None):
        return self.async_external_step(step_id="auth", url="http://127.0.0.1/sign-in")


def _integration(hass: HomeAssistant, domain: str, name: str, files: set[str] | None = None) -> None:
    mock_integration(hass, MockModule(domain, async_setup_entry=AsyncMock(return_value=True),
                                      async_unload_entry=AsyncMock(return_value=True),
                                      partial_manifest={"config_flow": True, "name": name}), top_level_files=files)
    mock_platform(hass, f"{domain}.config_flow", None)


@pytest.fixture
async def found(hass: HomeAssistant):
    await setup_integration(hass)
    _integration(hass, "bulbco", "BulbCo")
    _integration(hass, "doorco", "DoorCo", {"lock.py"})
    _integration(hass, "pinco", "PinCo")
    _integration(hass, "cloudco", "CloudCo")
    with (mock_config_flow("bulbco", ConfirmFlow), mock_config_flow("doorco", ConfirmFlow),
          mock_config_flow("pinco", PinFlow), mock_config_flow("cloudco", SignInFlow)):
        ids = {}
        for domain, source, info in (("bulbco", "zeroconf", {"name": "Porch Bulb"}), ("doorco", "dhcp", {"name": "Side Door"}),
                                     ("pinco", "homekit", {}), ("cloudco", "ssdp", {})):
            r = await hass.config_entries.flow.async_init(domain, context={"source": source}, data=info)
            ids[domain] = r["flow_id"]
        mine = await hass.config_entries.flow.async_init("bulbco", context={"source": "user"}, data={})  # someone's own Add: not a discovery
        ids["user"] = mine["flow_id"]
        yield ids


async def test_list_shows_discoveries_only_with_what_each_needs(hass: HomeAssistant, found) -> None:
    res = await call(hass, "discovered", {"op": "list"})
    rows = {r["integration"]: r for r in res.data["discovered"]}
    assert set(rows) == {"bulbco", "doorco", "pinco", "cloudco"}  # the user-started flow is left out
    assert found["user"] not in {r["flow_id"] for r in res.data["discovered"]}
    bulb = rows["bulbco"]
    assert bulb["integration_name"] == "BulbCo" and bulb["source"] == "zeroconf"
    assert bulb["device"] == {"name": "Porch Bulb", "model": "A19"} and bulb["needs"] == {"kind": "confirm"}
    assert rows["pinco"]["needs"]["kind"] == "fields" and rows["pinco"]["needs"]["secret"]
    assert rows["pinco"]["needs"]["fields"][0]["name"] == "pairing_code" and rows["pinco"]["needs"]["fields"][0]["type"] == "string"
    assert rows["cloudco"]["needs"] == {"kind": "sign_in"}
    assert rows["doorco"]["guarded"] == ["lock"] and "guarded" not in bulb
    assert res.data["note"].endswith("Changes nothing.")


async def test_accept_needs_yes_then_adds_and_undo_removes(hass: HomeAssistant, found) -> None:
    no = await call(hass, "discovered", {"op": "accept", "flow_id": found["bulbco"]})
    assert no.data["accepted"] is False and "confirmed=true" in no.data["error"]
    assert not hass.config_entries.async_entries("bulbco")
    yes = await call(hass, "discovered", {"op": "accept", "flow_id": found["bulbco"], "confirmed": True})
    assert yes.data["accepted"] is True and yes.data["added"]["title"] == "Porch Bulb"
    entry_id = yes.data["added"]["entry_id"]
    assert hass.config_entries.async_get_entry(entry_id)
    log = await call(hass, "changes")
    assert log.data["changes"][0]["what"] == "add_integration"
    await call(hass, "undo", {"change_id": yes.data["change_id"]})
    assert hass.config_entries.async_get_entry(entry_id) is None


async def test_accept_refuses_fields_sign_in_and_guarded_without_yes(hass: HomeAssistant, found) -> None:
    pin = await call(hass, "discovered", {"op": "accept", "flow_id": found["pinco"], "confirmed": True})
    assert pin.data["accepted"] is False and "PinCo needs details to fill in" in pin.data["error"]
    # The no is the start of the answer: a setup screen in front of the person, by a tool when there is one, and where it waits when not.
    assert "Console's `connect`, with what = PinCo" in pin.data["error"] and "list of discovered devices" in pin.data["error"]
    cloud = await call(hass, "discovered", {"op": "accept", "flow_id": found["cloudco"], "confirmed": True})
    assert cloud.data["accepted"] is False and "sign-in" in cloud.data["error"]
    door = await call(hass, "discovered", {"op": "accept", "flow_id": found["doorco"]})
    assert door.data["accepted"] is False and "lock" in door.data["error"]
    assert not hass.config_entries.async_entries("doorco") and not hass.config_entries.async_entries("pinco")
    mine = await call(hass, "discovered", {"op": "accept", "flow_id": found["user"], "confirmed": True})
    assert mine.error and "no discovered device" in mine.data["error"]
    door_yes = await call(hass, "discovered", {"op": "accept", "flow_id": found["doorco"], "confirmed": True})
    assert door_yes.data["accepted"] is True


async def test_accept_many_adds_only_the_approved_plain_ones(hass: HomeAssistant, found) -> None:
    other = await hass.config_entries.flow.async_init("bulbco", context={"source": "zeroconf"}, data={"name": "Not Mine"})
    ids = ["gone", found["doorco"], found["pinco"], found["user"], found["bulbco"], found["bulbco"]]
    no = await call(hass, "discovered", {"op": "accept_many", "flow_ids": ids})
    assert no.data["accepted"] is False and not hass.config_entries.async_entries("bulbco")
    empty = await call(hass, "discovered", {"op": "accept_many", "flow_ids": [], "confirmed": True})
    assert empty.error
    res = await call(hass, "discovered", {"op": "accept_many", "flow_ids": ids, "confirmed": True})
    rows = {r["flow_id"]: r for r in res.data["results"]}
    assert res.data["added"] == 1 and res.data["not_added"] == 4 and res.data["ok"] is False
    assert rows[found["bulbco"]]["accepted"] is True  # last in the list: the failures before it didn't stop it
    assert rows[found["doorco"]]["guarded"] == ["lock"] and not hass.config_entries.async_entries("doorco")
    assert not hass.config_entries.async_entries("pinco")
    assert [e.title for e in hass.config_entries.async_entries("bulbco")] == ["Porch Bulb"]
    left = await call(hass, "discovered", {"op": "list"})
    assert other["flow_id"] in {r["flow_id"] for r in left.data["discovered"]}  # not on the list: untouched
    await call(hass, "undo", {"change_id": rows[found["bulbco"]]["change_id"]})
    assert not hass.config_entries.async_entries("bulbco")
    again = await call(hass, "discovered", {"op": "accept_many", "flow_ids": [found["bulbco"]], "confirmed": True})
    assert again.data["added"] == 0


async def test_accept_many_survives_a_crashing_setup(hass: HomeAssistant, found) -> None:
    second = await hass.config_entries.flow.async_init("bulbco", context={"source": "zeroconf"}, data={"name": "Second"})
    real = hass.config_entries.flow.async_configure

    async def configure(flow_id, user_input=None):
        if flow_id == found["bulbco"]:
            raise RuntimeError("secret detail")
        return await real(flow_id, user_input)

    with patch.object(hass.config_entries.flow, "async_configure", configure):
        res = await call(hass, "discovered", {"op": "accept_many", "flow_ids": [found["bulbco"], second["flow_id"]], "confirmed": True})
    assert [r["accepted"] for r in res.data["results"]] == [False, True]
    assert "secret detail" not in str(res.data)


class WizFlow(config_entries.ConfigFlow):
    async def async_step_integration_discovery(self, info):
        await self.async_set_unique_id(info["mac_address"])
        self._abort_if_unique_id_configured(updates={"host": info["ip_address"]})
        self.context["title_placeholders"] = {"name": f"WiZ {info['mac_address'][-6:]}", "host": info["ip_address"]}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title=self.context["title_placeholders"]["name"], data={})
        return self.async_show_form(step_id="discovery_confirm")


NEW, ADDED, IGNORED = "a8bb50000001", "a8bb50000002", "a8bb50000003"


@pytest.fixture
async def wiz(hass: HomeAssistant, monkeypatch):
    await setup_integration(hass)
    _integration(hass, "wiz", "WiZ")
    MockConfigEntry(domain="wiz", unique_id=ADDED, data={"host": "10.0.0.2"}).add_to_hass(hass)
    MockConfigEntry(domain="wiz", unique_id=IGNORED, source="ignore").add_to_hass(hass)
    searches = []
    monkeypatch.setattr(N, "wiz_discover", lambda net, subs: searches.append(1) or {NEW: "10.0.0.1", ADDED: "10.0.0.9", IGNORED: "10.0.0.3"})
    with mock_config_flow("wiz", WizFlow):
        yield searches


async def test_search_lists_new_ones_and_adds_nothing(hass: HomeAssistant, wiz) -> None:
    with patch("homeassistant.components.onboarding.async_is_onboarded", return_value=True):
        res = await call(hass, "discovered", {"op": "search"})
        again = await call(hass, "discovered", {"op": "search"})
    assert res.data["answered"] == {"wiz": 3} and len(res.data["new"]) == 1 and res.data["already_known"] == 2
    assert again.data["new"] == [] and again.data["already_known"] == 3  # safe to run again
    entries = hass.config_entries.async_entries("wiz")
    assert {e.unique_id for e in entries} == {ADDED, IGNORED}
    assert next(e for e in entries if e.unique_id == ADDED).data == {"host": "10.0.0.2"}  # its address wasn't touched
    rows = (await call(hass, "discovered", {"op": "list"})).data["discovered"]
    assert [r["needs"] for r in rows if r["integration"] == "wiz"] == [{"kind": "confirm"}]
    yes = await call(hass, "discovered", {"op": "accept_many", "flow_ids": res.data["new"], "confirmed": True})
    assert yes.data["ok"] is True and yes.data["added"] == 1 and yes.data["results"][0]["loaded"] is True


async def test_search_waits_for_home_assistants_first_setup(hass: HomeAssistant, wiz) -> None:
    with patch("homeassistant.components.onboarding.async_is_onboarded", return_value=False):
        res = await call(hass, "discovered", {"op": "search"})
    assert res.error and "first setup" in res.data["error"]
    assert wiz == [] and not hass.config_entries.flow.async_progress_by_handler("wiz")


async def test_accept_many_says_when_an_added_device_isnt_working(hass: HomeAssistant, found) -> None:
    mock_integration(hass, MockModule("bulbco", async_setup_entry=AsyncMock(side_effect=ConfigEntryNotReady),
                                      partial_manifest={"config_flow": True, "name": "BulbCo"}))
    res = await call(hass, "discovered", {"op": "accept_many", "flow_ids": [found["bulbco"]], "confirmed": True})
    assert res.data["added"] == 1 and res.data["added_not_working"] == 1 and res.data["ok"] is False
    assert res.data["results"][0]["loaded"] is False and res.data["results"][0]["change_id"]


async def test_search_covers_every_brand_and_source_without_a_helper(hass: HomeAssistant, found, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.sunrise.discovered.HELPERS", {})
    for finder in ("zeroconf", "dhcp"):
        hass.config.components.add(finder)
    with patch("homeassistant.components.onboarding.async_is_onboarded", return_value=True):
        res = await call(hass, "discovered", {"op": "search"})
    rows = {r["integration"]: r for r in res.data["discovered"]}
    assert {d: r["source"] for d, r in rows.items()} == {"bulbco": "zeroconf", "doorco": "dhcp", "pinco": "homekit", "cloudco": "ssdp"}
    assert rows["bulbco"]["needs"] == {"kind": "confirm"} and rows["cloudco"]["needs"] == {"kind": "sign_in"}
    assert rows["doorco"]["guarded"] == ["lock"]
    assert res.data["finders"] == {"loaded": ["zeroconf", "dhcp"], "not_loaded": ["ssdp", "bluetooth", "usb"]}
    assert not hass.config_entries.async_entries("bulbco")
    yes = await call(hass, "discovered", {"op": "accept_many", "flow_ids": [rows["bulbco"]["flow_id"]], "confirmed": True})
    assert yes.data["ok"] is True and yes.data["added"] == 1


async def test_a_failing_helper_doesnt_hide_other_brands(hass: HomeAssistant, found, monkeypatch) -> None:
    helper = AsyncMock()
    helper.search.side_effect = OSError("secret detail")
    monkeypatch.setattr("custom_components.sunrise.discovered.HELPERS", {"anyco": helper})
    with patch("homeassistant.components.onboarding.async_is_onboarded", return_value=True):
        res = await call(hass, "discovered", {"op": "search"})
    assert res.data["helpers_failed"] == [{"integration": "anyco", "reason": "OSError"}] and res.data["count"] == 4
    assert "secret detail" not in str(res.data)


@pytest.mark.parametrize("source", ["bluetooth", "usb", "mqtt", "hardware", "esphome"])
async def test_search_and_accept_work_for_other_sources(hass: HomeAssistant, monkeypatch, source) -> None:
    await setup_integration(hass)
    _integration(hass, "sensorco", "SensorCo")
    monkeypatch.setattr("custom_components.sunrise.discovered.HELPERS", {})
    flow = type("Flow", (ConfirmFlow,), {f"async_step_{source}": ConfirmFlow._found})
    with mock_config_flow("sensorco", flow), patch("homeassistant.components.onboarding.async_is_onboarded", return_value=True):
        r = await hass.config_entries.flow.async_init("sensorco", context={"source": source}, data={"name": "Hall Sensor"})
        res = await call(hass, "discovered", {"op": "search"})
        assert [(x["flow_id"], x["source"]) for x in res.data["discovered"]] == [(r["flow_id"], source)]
        yes = await call(hass, "discovered", {"op": "accept", "flow_id": r["flow_id"], "confirmed": True})
    assert yes.data["accepted"] is True and yes.data["loaded"] is True
