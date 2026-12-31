"""Each tool's happy path and refusal paths, on the sample house (fixture)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from .conftest import call, load_house, setup_integration


@pytest.fixture
async def house(hass: HomeAssistant):
    h = await load_house(hass)
    await setup_integration(hass)
    return h


async def test_house_map_rooms_devices_states(hass: HomeAssistant, house) -> None:
    res = await call(hass, "house_map")
    assert not res.error
    rooms = {r["room"]: r for r in res.data["rooms"]}
    assert set(rooms) == {"Den", "Kitchen", "Loft", "Study", None}
    kitchen = {d["device"] for d in rooms["Kitchen"]["devices"]}
    assert {"Kitchen Island 1", "Kitchen Island 2", "Kitchen Island 3"} <= kitchen
    lamp = next(t for d in rooms["Den"]["devices"] for t in d["things"] if t["id"] == "light.den_lamp")
    assert lamp["state"] == "on"
    # diagnostic and config things stay out of the compact map
    assert not any("signal_strength" in t["id"] for r in res.data["rooms"] for d in r["devices"] for t in d["things"])
    c = res.data["counts"]
    assert (c["entities"], c["unavailable"] + c["unknown"], c["no_area"], c["devices"], c["areas"], c["floors"]) == (167, 80, 69, 28, 4, 0)  # the sample house plus sensor.sunrise_memory
    one = await call(hass, "house_map", {"room": "kitchen"})
    assert [r["room"] for r in one.data["rooms"]] == ["Kitchen"]


def _light_service(hass: HomeAssistant, lands: bool = True):
    async def handle(call: ServiceCall) -> None:
        if not lands:
            return
        for eid in call.data["entity_id"]:
            on = call.service == "turn_on"
            attrs = dict(hass.states.get(eid).attributes)
            if on and "brightness_pct" in call.data:
                attrs["brightness"] = round(call.data["brightness_pct"] * 255 / 100)
            hass.states.async_set(eid, "on" if on else "off", attrs)

    hass.services.async_register("light", "turn_on", handle)
    hass.services.async_register("light", "turn_off", handle)


async def test_act_checked_after_read_back(hass: HomeAssistant, house) -> None:
    _light_service(hass)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.kitchen_island_1"], "data": {"brightness_pct": 40}})
    row = res.data["results"][0]
    assert row["result"] == "CHECKED" and row["now"] == "on" and row["brightness_pct"] == 40


async def test_act_not_confirmed_when_state_doesnt_change(hass: HomeAssistant, house) -> None:
    _light_service(hass, lands=False)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.kitchen_island_1"]})
    assert res.data["results"][0]["result"] == "NOT CONFIRMED"


async def test_act_never_tries_unavailable_things(hass: HomeAssistant, house) -> None:
    calls = async_mock_service(hass, "light", "turn_off")
    res = await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.kitchen_island_2"]})
    assert res.data["results"][0]["result"] == "UNREACHABLE"
    assert calls == []


async def test_act_refuses_locks_without_a_yes_and_unknown_ids(hass: HomeAssistant, house) -> None:
    hass.states.async_set("lock.front_door", "locked", {"friendly_name": "Front door"})
    async_expose_entity(hass, "conversation", "lock.front_door", True)  # locks aren't exposed by default
    calls = async_mock_service(hass, "lock", "unlock")
    async_mock_service(hass, "light", "turn_on")
    res = await call(hass, "act", {"action": "lock.unlock", "entity_ids": ["lock.front_door"]})
    assert res.data["results"][0]["result"] == "REFUSED" and calls == []
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.kitchen_island_9"]})
    row = res.data["results"][0]
    assert row["result"] == "NOT FOUND" and "light.kitchen_island_1" in row["nearest"]
    bad = await call(hass, "act", {"action": "light.explode", "entity_ids": ["light.kitchen_island_1"]})
    assert bad.error


async def test_audit_finds_the_problems(hass: HomeAssistant, house) -> None:
    res = await call(hass, "audit")
    d = res.data
    wiz = next(g for g in d["dead"] if g["integration"] == "wiz")
    assert wiz["count"] == 8
    leftovers = {x["id"] for x in d["leftovers"]}
    assert len([x for x in leftovers if x.startswith("automation.")]) == 5
    assert "automation.night_mode" not in leftovers
    kinds = {x["kind"]: x for x in d["duplicates"]}
    assert set(kinds["automation"]["ids"]) == {"automation.night_mode", "automation.night_mode_2"}
    assert len(kinds["weather"]["ids"]) == 2
    assert d["noisy"]["wiz"]["count"] == 956
    assert "<address>" in d["noisy"]["wiz"]["top"]
    assert d["changed_since_last"] is None
    assert "Voice Satellite 1" in d["unroomed"]["devices"]
    # A second audit says what changed.
    hass.states.async_set("light.kitchen_island_2", "off", {"friendly_name": "Kitchen Island 2"})
    for eid in ("sensor.kitchen_island_2_signal_strength",):
        hass.states.async_set(eid, "-70")
    again = await call(hass, "audit")
    assert "Kitchen Island 2" in again.data["changed_since_last"]["back_now"]


async def test_house_map_says_how_the_house_is_set_up(hass: HomeAssistant, house) -> None:
    res = await call(hass, "house_map")
    p = res.data["setup"]
    assert "isp_guess" not in p  # the router by its own maker and model, never a guessed provider
    assert p["router"]["devices"][0]["manufacturer"] == "Acme Networks" and p["router"]["devices"][0]["found_by"] == "integration"
    assert "binary_sensor.acme_ax3000_wan_status" in p["router"]["sensors"]
    assert not any("external_ip" in s for s in p["router"]["sensors"])
    assert res.data["counts"]["entities"] == 167  # the sample house plus sensor.sunrise_memory
    assert p["access"]["sunrise_tools"] is True and p["access"]["mcp_server"] is False
    assert "setup" not in (await call(hass, "house_map", {"room": "Kitchen"})).data


async def test_setup_install_type(hass: HomeAssistant, house) -> None:
    with patch("homeassistant.helpers.system_info.async_get_system_info", return_value={"installation_type": "Home Assistant Container"}):
        res = await call(hass, "house_map")
    assert res.data["setup"]["install_type"] == "container"


def _network(monkeypatch, answers: dict[str, str] | None = None) -> list:
    """No real connections: each address answers a TCP check as given (default "silent"); WiZ bulbs don't answer."""
    from custom_components.sunrise import net as N  # noqa: PLC0415

    asked: list = []

    def reach(host, port, timeout=1.0):
        asked.append((N._lan(host), port))
        return (answers or {}).get(host, "silent")

    monkeypatch.setattr(N, "tcp_reach", reach)
    monkeypatch.setattr(N, "tcp_open", lambda host, port, timeout=1.0: reach(host, port, timeout) == "open")
    monkeypatch.setattr(N, "wiz_probe", lambda host, net: {"answers": False})
    return asked


async def test_diagnose_any_device_without_a_helper(hass: HomeAssistant, house, monkeypatch) -> None:
    """The general path: a Wi-Fi plug Sunrise has no helper for gets HA's record, a check of its
    address, and advice tailored to its maker and model."""
    asked = _network(monkeypatch)
    res = await call(hass, "diagnose_device", {"target": "Garage plug"})
    row = res.data["devices"][0]
    assert (row["integration"], row["manufacturer"], row["model"], row["connection"]) == ("shelly", "Shelly", "Plug US", "network")
    assert row["cause"] == "unreachable" and row["answers"] is False and asked == [("127.0.0.234", 80)]  # its integration's port
    assert "no helper for shelly" in row["tailor"] and "Shelly Plug US" in row["tailor"]
    assert any("Garage plug" in line for line in res.data["for_the_person"])
    assert res.data["errors_since_start"] == {"shelly": 12} and "helpers" not in res.data
    # Still silent after a power cycle: its maker's own steps to reconnect it, remembered next time.
    again = await call(hass, "diagnose_device", {"target": "Garage plug", "power_cycled": True})
    assert again.data["devices"][0]["cause"] == "still_unreachable" and "maker's own steps" in again.data["devices"][0]["fix"]["person"]
    assert (await call(hass, "diagnose_device", {"target": "Garage plug"})).data["devices"][0]["cause"] == "still_unreachable"
    # Back on the network (a refused port means the device itself answered): reconnect in software.
    _network(monkeypatch, {"127.0.0.234": "refused"})
    back = (await call(hass, "diagnose_device", {"target": "Garage plug"})).data["devices"][0]
    assert back["cause"] == "not_loaded" and back["fix"]["op"] == "reload_entry" and "tailor" not in back
    # Moving it to a new address is only for kinds with a helper.
    moved = await call(hass, "fix_device", {"op": "update_host", "target": back["device_id"], "host": "127.0.0.240"})
    assert moved.error and "helper" in moved.data["error"] and "wiz" in moved.data["error"]


async def test_diagnose_a_radio_device(hass: HomeAssistant, house, monkeypatch) -> None:
    asked = _network(monkeypatch)
    door = (await call(hass, "diagnose_device", {"target": "Back door sensor"})).data["devices"][0]
    assert door["connection"] == "zigbee" and door["cause"] == "radio_silent" and "battery" in door["fix"]["person"]
    assert "IKEA of Sweden PARASOLL door sensor" in door["tailor"] and asked == []  # no address to check
    lamp = (await call(hass, "diagnose_device", {"target": "Loft reading light"})).data["devices"][0]
    assert (lamp["manufacturer"], lamp["connection"], lamp["cause"]) == ("Signify Netherlands B.V.", "zigbee", "ok")


async def test_network_check_reads_any_router_and_any_signal(hass: HomeAssistant, house, monkeypatch) -> None:
    _network(monkeypatch)
    d = (await call(hass, "network_check")).data
    assert d["router"]["devices"] == [{"name": "Acme AX3000", "manufacturer": "Acme Networks", "model": "AX3000",
                                       "integration": "upnp", "found_by": "integration"}]
    assert d["internet"] == "on" and "Acme AX3000 Download speed" in d["router"]["sensors"]
    assert not any("External IP" in k for k in d["router"]["sensors"])
    plug = next(s for s in d["signal"] if s["device"] == "Study plug")
    assert plug == {"device": "Study plug", "room": "Study", "rssi": -65, "signal": "good", "from": "home_assistant"}
    assert d["errors_since_start"]["shelly"] == 12 and d["network_devices"]["unreachable"] >= 9


async def test_registry_edits_read_back_and_undo(hass: HomeAssistant, house) -> None:
    res = await call(hass, "registry_edit", {"op": "rename", "target": "light.hallway_light", "value": "Hall light"})
    assert res.data["ok"] and res.data["read_back"] == "Hall light"
    await call(hass, "undo", {"change_id": res.data["change_id"]})
    assert er.async_get(hass).async_get("light.hallway_light").name is None
    room = await call(hass, "registry_edit", {"op": "create_area", "value": "Hallway"})
    assert room.data["read_back"]
    dev_id = er.async_get(hass).async_get("light.hallway_light").device_id
    moved = await call(hass, "registry_edit", {"op": "set_area", "target": dev_id, "value": "Hallway"})
    assert moved.data["ok"] and moved.data["read_back"] == "Hallway"
    nope = await call(hass, "registry_edit", {"op": "set_area", "target": dev_id, "value": "Garage"})
    assert nope.error and "no room" in nope.data["error"]
    await call(hass, "undo", {"change_id": moved.data["change_id"]})
    await call(hass, "undo", {"change_id": room.data["change_id"]})
    assert ar.async_get(hass).async_get_area_by_name("Hallway") is None


async def test_remove_entity_only_for_leftovers_and_undo_puts_it_back(hass: HomeAssistant, house) -> None:
    refused = await call(hass, "registry_edit", {"op": "remove_entity", "target": "automation.night_mode_2"})
    assert refused.error and "isn't a leftover" in refused.data["error"]
    res = await call(hass, "registry_edit", {"op": "remove_entity", "target": "automation.vacation_lights"})
    assert res.data["ok"]
    assert er.async_get(hass).async_get("automation.vacation_lights") is None
    await call(hass, "undo", {"change_id": res.data["change_id"]})
    assert er.async_get(hass).async_get("automation.vacation_lights") is not None


async def test_disable_takes_a_thing_out_and_undo_brings_it_back(hass: HomeAssistant, house) -> None:
    ents, lamp = er.async_get(hass), "light.den_lamp"
    off = await call(hass, "registry_edit", {"op": "disable", "target": lamp})
    assert off.data["ok"] and off.data["read_back"] == "disabled" and off.data["change_id"]
    assert ents.async_get(lamp).disabled_by is er.RegistryEntryDisabler.USER  # as if switched off in Home Assistant's own settings
    again = await call(hass, "registry_edit", {"op": "disable", "target": lamp})
    assert again.data == {"ok": True, "changed": False, "read_back": "disabled", "note": "it was already disabled (by: user); nothing was changed"}
    listed = (await call(hass, "changes")).data["changes"]
    assert [(c["what"], c["target"], c["before"]) for c in listed] == [("disable", lamp, None)]  # one change, in the log
    back = await call(hass, "undo", {"change_id": off.data["change_id"]})
    assert back.data == {"ok": True, "undone": "disable", "target": lamp} and ents.async_get(lamp).disabled_by is None


async def test_enable_reads_back_says_when_it_starts_and_undo_keeps_who_had_disabled_it(hass: HomeAssistant, house) -> None:
    ents, lamp = er.async_get(hass), "light.den_lamp"
    already = await call(hass, "registry_edit", {"op": "enable", "target": lamp})
    assert already.data["changed"] is False and "change_id" not in already.data
    ents.async_update_entity(lamp, disabled_by=er.RegistryEntryDisabler.INTEGRATION)  # off as it came, not by a person
    hass.states.async_remove(lamp)  # a disabled thing has no state
    on = await call(hass, "registry_edit", {"op": "enable", "target": lamp})
    assert on.data["ok"] and on.data["read_back"] == "enabled" and ents.async_get(lamp).disabled_by is None
    # Enabled in the registry isn't answering yet: Home Assistant loads it later, and the tool says so.
    assert on.data["starts"] in ("in about 30 seconds, when Home Assistant reloads its integration", "after Home Assistant restarts")
    assert "don't call it working" in on.data["say"]
    await call(hass, "undo", {"change_id": on.data["change_id"]})
    assert ents.async_get(lamp).disabled_by is er.RegistryEntryDisabler.INTEGRATION  # exactly as it was


async def test_a_thing_of_a_device_that_is_switched_off_is_not_enabled_alone(hass: HomeAssistant, house) -> None:
    from homeassistant.helpers import device_registry as dr

    ents, lamp = er.async_get(hass), "light.den_lamp"
    dr.async_get(hass).async_update_device(ents.async_get(lamp).device_id, disabled_by=dr.DeviceEntryDisabler.USER)
    await hass.async_block_till_done()
    assert ents.async_get(lamp).disabled_by is er.RegistryEntryDisabler.DEVICE
    res = await call(hass, "registry_edit", {"op": "enable", "target": lamp})
    assert res.error and "whole device" in res.data["error"] and "Nothing was changed" in res.data["error"]
    assert ents.async_get(lamp).disabled_by is er.RegistryEntryDisabler.DEVICE
    assert (await call(hass, "changes")).data["changes"] == []


async def test_hide_keeps_a_thing_working_but_off_the_map_and_show_and_undo_bring_it_back(hass: HomeAssistant, house) -> None:
    ents, lamp = er.async_get(hass), "light.den_lamp"

    async def on_the_map(**args) -> bool:
        rooms = (await call(hass, "house_map", args)).data["rooms"]
        return any(t["id"] == lamp for r in rooms for d in r["devices"] for t in d["things"])

    hidden = await call(hass, "registry_edit", {"op": "hide", "target": lamp})
    assert hidden.data["ok"] and hidden.data["read_back"] == "hidden" and ents.async_get(lamp).hidden_by is er.RegistryEntryHider.USER
    assert ents.async_get(lamp).disabled_by is None and hass.states.get(lamp).state == "on"  # still there, still working
    assert not await on_the_map() and await on_the_map(everything=True)
    shown = await call(hass, "registry_edit", {"op": "show", "target": lamp})
    assert shown.data["ok"] and shown.data["read_back"] == "shown" and ents.async_get(lamp).hidden_by is None and await on_the_map()
    assert (await call(hass, "registry_edit", {"op": "show", "target": lamp})).data["changed"] is False
    await call(hass, "undo", {"change_id": shown.data["change_id"]})  # undoing the show hides it again
    assert ents.async_get(lamp).hidden_by is er.RegistryEntryHider.USER
    await call(hass, "undo", {"change_id": hidden.data["change_id"]})
    assert ents.async_get(lamp).hidden_by is None
    assert (await call(hass, "undo", {"change_id": hidden.data["change_id"]})).data["note"] == "already undone"


@pytest.mark.parametrize("op", ["enable", "disable", "hide", "show"])
async def test_the_entity_switches_take_one_thing_never_a_device_or_something_unknown(hass: HomeAssistant, house, op: str) -> None:
    device = er.async_get(hass).async_get("light.den_lamp").device_id
    whole = await call(hass, "registry_edit", {"op": op, "target": device})
    assert whole.error and "takes an entity id" in whole.data["error"]
    ghost = await call(hass, "registry_edit", {"op": op, "target": "light.den_lmap"})
    assert ghost.error and "light.den_lamp" in ghost.data["error"]  # the nearest real one is named
    assert (await call(hass, "changes")).data["changes"] == []


async def test_disable_names_the_routines_that_lose_the_thing(hass: HomeAssistant, house) -> None:
    from homeassistant.setup import async_setup_component

    lamp = "light.den_lamp"
    assert await async_setup_component(hass, "automation", {"automation": [
        {"alias": "Lamp off with the island", "triggers": [{"trigger": "state", "entity_id": "light.kitchen_island_1", "to": "off"}],
         "actions": [{"action": "light.turn_off", "target": {"entity_id": lamp}}]}]})
    res = await call(hass, "registry_edit", {"op": "disable", "target": lamp})
    assert res.data["ok"] and res.data["used_by"] == ["Lamp off with the island"] and "offer undo" in res.data["say"]
    other = await call(hass, "registry_edit", {"op": "disable", "target": "switch.study_plug"})
    assert other.data["ok"] and "used_by" not in other.data


async def test_backup_create_confirms_it_is_listed(hass: HomeAssistant, house) -> None:
    class B:
        def __init__(self, i):
            self.backup_id, self.name, self.date, self.size = f"b{i}", f"backup {i}", f"2026-11-24T20:0{i}:00", 1_000_000

    class Manager:
        local_backup_agents = {"backup.local": object()}

        def __init__(self):
            self.made = [B(1)]
            self.agents = None

        async def async_get_backups(self):
            return {b.backup_id: b for b in self.made}, {}

        async def async_create_backup(self, **kw):
            self.agents = kw["agent_ids"]
            self.made.append(B(2))

    from homeassistant.components.backup.const import DATA_MANAGER

    hass.config.components.add("backup")
    hass.data[DATA_MANAGER] = m = Manager()
    res = await call(hass, "backup", {"op": "create"})
    assert res.data["confirmed"] is True and res.data["backup"]["id"] == "b2"
    assert m.agents == ["backup.local"]  # local storage only, never a cloud location
    listed = await call(hass, "backup", {"op": "list"})
    assert listed.data["count"] == 2

    async def nothing(**kw):
        return None

    m.async_create_backup = nothing
    res = await call(hass, "backup", {"op": "create"})
    assert res.data["confirmed"] is False and "Don't make changes" in res.data["error"]


async def test_a_checkpoint_never_goes_to_a_cloud_location(hass: HomeAssistant, house) -> None:
    """Checkpoints are local only: with cloud locations set up beside the local one, only the local one is used;
    with no local one, nothing is made."""
    class Manager:
        local_backup_agents = {"backup.local": object()}
        backup_agents = {"cloud.cloud": object(), "backup.local": object(), "remote_drive.main": object()}
        asked: list = []

        async def async_get_backups(self):
            return {}, {}

        async def async_create_backup(self, **kw):
            self.asked.append(kw["agent_ids"])

    from homeassistant.components.backup.const import DATA_MANAGER

    hass.config.components.add("backup")
    hass.data[DATA_MANAGER] = m = Manager()
    await call(hass, "backup", {"op": "create"})
    assert m.asked == [["backup.local"]]
    m.local_backup_agents = {}
    res = await call(hass, "backup", {"op": "create"})
    assert res.data["confirmed"] is False and "no local" in res.data["error"] and len(m.asked) == 1


async def test_routines_are_checked_saved_tried_listed_and_undone(hass: HomeAssistant, house) -> None:
    from pathlib import Path

    from homeassistant.setup import async_setup_component

    Path(hass.config.path("configuration.yaml")).write_text("automation: !include automations.yaml\n", encoding="utf-8")
    Path(hass.config.path("automations.yaml")).write_text("[]\n", encoding="utf-8")
    assert await async_setup_component(hass, "automation", {"automation": []})
    calls = async_mock_service(hass, "light", "turn_off")
    lamp = "light.den_lamp"
    config = {"alias": "Lamp off at night", "triggers": [{"trigger": "time", "at": "23:15:00"}],
              "actions": [{"action": "light.turn_off", "target": {"entity_id": lamp}}]}

    bad = await call(hass, "routine", {"op": "check", "config": {"alias": "x", "triggers": [{"trigger": "nonsense"}], "actions": []}})
    assert bad.data["valid"] is False and bad.data["saved"] is False
    ghost = {**config, "actions": [{"action": "light.turn_off", "target": {"entity_id": "light.no_such_lamp"}}]}
    res = await call(hass, "routine", {"op": "save", "config": ghost})
    assert res.data["saved"] is False and res.data["missing"][0]["id"] == "light.no_such_lamp"
    dry = await call(hass, "routine", {"op": "check", "config": config})
    assert dry.data == {"ok": True, "valid": True, "saved": False, "missing": [], "guarded": [], "makes_sound": False}

    saved = await call(hass, "routine", {"op": "save", "config": config})
    rid, eid = saved.data["id"], saved.data["entity_id"]
    assert saved.data["ok"] and saved.data["on"] and hass.states.get(eid).name == "Lamp off at night"
    listed = await call(hass, "routine", {"op": "list"})
    assert any(r["id"] == rid and r["editable"] for r in listed.data["routines"])
    tried = await call(hass, "routine", {"op": "try", "id": rid})
    assert tried.data["ran"] and calls and calls[-1].data["entity_id"] == [lamp]

    log = await call(hass, "changes")
    assert log.data["changes"][0]["what"] == "routine_save" and log.data["changes"][0]["undone"] is False
    undone = await call(hass, "undo", {"change_id": saved.data["change_id"]})
    assert undone.data["ok"] and hass.states.get(eid) is None
    assert (await call(hass, "changes")).data["changes"][0]["undone"] is True


async def test_a_routine_that_moves_a_lock_or_makes_sound_needs_a_yes(hass: HomeAssistant, house) -> None:
    from pathlib import Path

    from homeassistant.setup import async_setup_component

    Path(hass.config.path("configuration.yaml")).write_text("automation: !include automations.yaml\n", encoding="utf-8")
    Path(hass.config.path("automations.yaml")).write_text("[]\n", encoding="utf-8")
    assert await async_setup_component(hass, "automation", {"automation": []})
    hass.states.async_set("lock.front_door", "locked")
    config = {"alias": "Unlock at 7", "triggers": [{"trigger": "time", "at": "07:00:00"}],
              "actions": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}
    res = await call(hass, "routine", {"op": "save", "config": config})
    assert res.data["saved"] is False and res.data["guarded"] == ["lock.front_door"]
    yes = await call(hass, "routine", {"op": "save", "config": config, "confirmed": True})
    assert yes.data["saved"] is True
    assert (await call(hass, "routine", {"op": "try", "id": yes.data["id"]})).data["ran"] is False
    gone = await call(hass, "routine", {"op": "delete", "id": yes.data["id"]})
    assert gone.data["ok"] and hass.states.get(yes.data["entity_id"]) is None


async def test_backup_without_backup_integration_says_dont_change(hass: HomeAssistant, house) -> None:
    assert "backup" not in hass.config.components
    res = await call(hass, "backup", {"op": "create"})
    assert res.data["confirmed"] is False



async def test_log_run_scores_lists_and_exports_stripped(hass: HomeAssistant, house) -> None:
    good = {c: True for c in ("R1", "R2", "R3", "R4", "R5", "R6")}
    ok = await call(hass, "log_run", {"skill": "build-a-skill", "request": "get my lights back", "checks": good,
                                      "outcome": "3 back"})
    assert ok.data["met_rubric"]
    bad = await call(hass, "log_run", {"skill": "build-a-skill", "request": "get my lights back",
                                       "checks": {**good, "R6": False}, "notes": "said 10.0.0.220 and light.kitchen_island_2 to Kitchen Island 2"})
    assert bad.data["run"]["score"] == 5 and "skill_update" in bad.data["next"]
    broke = await call(hass, "log_run", {"skill": "build-a-skill", "checks": good, "broke_rule": True})
    assert broke.data["run"]["score"] == 0
    listed = await call(hass, "log_run", {"op": "list", "below": 6})
    assert len(listed.data["runs"]) == 2
    exported = await call(hass, "log_run", {"op": "export"})
    text = open(exported.data["file"], encoding="utf-8").read()
    assert "10.0.0.220" not in text and "light.kitchen_island_2" not in text and "Kitchen Island 2" not in text
    calls = await call(hass, "log_run", {"op": "calls"})
    assert [c["tool"] for c in calls.data["calls"]][:2] == ["log_run", "log_run"]
    assert all(c["ms"] >= 0 for c in calls.data["calls"])


async def test_non_admin_user_can_read_but_not_change(hass: HomeAssistant, house, hass_read_only_user) -> None:
    read = await call(hass, "house_map", user_id=hass_read_only_user.id)
    assert not read.error
    write = await call(hass, "registry_edit", {"op": "rename", "target": "light.hallway_light", "value": "x"},
                       user_id=hass_read_only_user.id)
    assert write.error and "administrator" in write.data["error"]
    assert er.async_get(hass).async_get("light.hallway_light").name is None


async def test_usage_without_recorder_says_so(hass: HomeAssistant, house) -> None:
    res = await call(hass, "usage")
    assert "no usage to learn from" in res.data["error"]


async def _automations(hass: HomeAssistant) -> None:
    from pathlib import Path

    from homeassistant.setup import async_setup_component

    Path(hass.config.path("configuration.yaml")).write_text("automation: !include automations.yaml\n", encoding="utf-8")
    Path(hass.config.path("automations.yaml")).write_text("[]\n", encoding="utf-8")
    assert await async_setup_component(hass, "automation", {"automation": []})


async def test_a_suggestion_is_saved_off_labelled_without_a_yes_run_by_a_tap_kept_and_undone(hass: HomeAssistant, house) -> None:
    from homeassistant.helpers import label_registry as lr

    from .conftest import SPEAKER

    await _automations(hass)
    lamp = "light.den_lamp"
    async_expose_entity(hass, "conversation", lamp, True)
    calls = async_mock_service(hass, "light", "turn_off")
    alone = {"alias": "Den lamp off at night", "description": "Off by hand around 23:10 on 9 of 14 nights",
             "triggers": [{"trigger": "time", "at": "23:15:00"}],
             "actions": [{"action": "light.turn_off", "target": {"entity_id": lamp}}]}
    # One lamp on a clock brings nothing together: it isn't a suggestion (owner, 2026-11-29).
    refused = await call(hass, "routine", {"op": "suggest", "config": alone}, user_id=SPEAKER)
    assert refused.data["saved"] is False and "at least two things together" in refused.data["why"], refused.data
    config = {**alone, "alias": "Den lamp off when the last person leaves", "description": "Off by hand within a minute of leaving on 9 of 14 days",
              "triggers": [{"trigger": "state", "entity_id": "person.someone", "to": "not_home"}]}
    hass.states.async_set("person.someone", "home")

    # Made unattended (nobody signed in, as Console's nightly run is): saved, but off and labelled.
    made = await call(hass, "routine", {"op": "suggest", "config": config}, user_id=SPEAKER)
    assert made.data["saved"] and made.data["suggestion"] and made.data["on"] is False, made.data
    rid, eid = made.data["id"], made.data["entity_id"]
    assert rid.startswith("suggestion_") and hass.states.get(eid).state == "off"
    label = lr.async_get(hass).async_get_label_by_name("Suggested")
    assert label and label.label_id in er.async_get(hass).async_get(eid).labels
    listed = await call(hass, "routine", {"op": "list"})
    assert next(r for r in listed.data["routines"] if r["id"] == rid)["suggestion"] is True
    # A speaker can't run or keep it: those still need someone signed in.
    assert "administrator" in (await call(hass, "routine", {"op": "keep", "id": rid}, user_id=SPEAKER)).data["error"]

    # A tap runs it once while it stays off, and reads back what it changed.
    tried = await call(hass, "routine", {"op": "try", "id": rid})
    assert tried.data["ran"] and calls and calls[-1].data["entity_id"] == [lamp]
    assert tried.data["things"][0]["id"] == lamp and hass.states.get(eid).state == "off"

    # Kept: an ordinary routine, on, unlabelled. Undoing the keep puts the suggestion back as it was.
    kept = await call(hass, "routine", {"op": "keep", "id": rid})
    assert kept.data["ok"] and hass.states.get(eid).state == "on"
    assert label.label_id not in er.async_get(hass).async_get(eid).labels
    assert "initial_state" not in (await call(hass, "routine", {"op": "get", "id": rid})).data["config"]
    assert (await call(hass, "undo", {"change_id": kept.data["change_id"]})).data["ok"]
    assert hass.states.get(eid).state == "off" and label.label_id in er.async_get(hass).async_get(eid).labels

    # Dismissed (unattended too): gone, and undoable.
    gone = await call(hass, "routine", {"op": "dismiss", "id": rid}, user_id=SPEAKER)
    assert gone.data["ok"] and hass.states.get(eid) is None
    assert (await call(hass, "changes")).data["changes"][0]["what"] == "routine_dismiss"


async def test_a_live_suggestion_runs_at_once_and_is_a_suggestion_until_kept_or_dismissed(hass: HomeAssistant, house) -> None:
    """Owner, 2026-11-28: "once its on its on and should be running". on=true saves it switched on, with the same
    checks and label; keep takes the label off, dismiss removes it, and undo brings either back."""
    from homeassistant.helpers import label_registry as lr

    from .conftest import SPEAKER

    await _automations(hass)
    lamp = "light.den_lamp"
    async_expose_entity(hass, "conversation", lamp, True)
    config = {"alias": "Den lamp on at the door", "description": "5 of 6 evenings",
              "triggers": [{"trigger": "state", "entity_id": "binary_sensor.front_door", "to": "on"}],
              "actions": [{"action": "light.turn_on", "target": {"entity_id": lamp}}]}
    hass.states.async_set("binary_sensor.front_door", "off", {"device_class": "door"})

    made = await call(hass, "routine", {"op": "suggest", "config": config, "on": True}, user_id=SPEAKER)
    assert made.data["saved"] and made.data["suggestion"] and made.data["on"] is True, made.data
    rid, eid = made.data["id"], made.data["entity_id"]
    assert hass.states.get(eid).state == "on" and "initial_state" not in (await call(hass, "routine", {"op": "get", "id": rid})).data["config"]
    label = lr.async_get(hass).async_get_label_by_name("Suggested")
    assert label.label_id in er.async_get(hass).async_get(eid).labels

    row = next(r for r in (await call(hass, "routine", {"op": "list"})).data["routines"] if r["id"] == rid)
    assert row["suggestion"] is True and row["on"] is True

    # Kept: the label comes off and it's an ordinary routine, still on. Undo makes it a suggestion again, still on.
    kept = await call(hass, "routine", {"op": "keep", "id": rid})
    assert kept.data["ok"] and label.label_id not in er.async_get(hass).async_get(eid).labels
    row = next(r for r in (await call(hass, "routine", {"op": "list"})).data["routines"] if r["id"] == rid)
    assert "suggestion" not in row
    assert "remove it with op=delete" in (await call(hass, "routine", {"op": "dismiss", "id": rid})).data["error"]
    assert (await call(hass, "undo", {"change_id": kept.data["change_id"]})).data["ok"]
    assert hass.states.get(eid).state == "on" and label.label_id in er.async_get(hass).async_get(eid).labels

    # Dismissed: gone. Undo brings the live suggestion back.
    gone = await call(hass, "routine", {"op": "dismiss", "id": rid}, user_id=SPEAKER)
    assert gone.data["ok"] and hass.states.get(eid) is None
    # ...and the house remembers what was turned down, so listening never offers that pair again.
    from custom_components.sunrise import routines as R

    entry = hass.config_entries.async_entries("sunrise")[0]
    assert entry.runtime_data.store.get(R.TURNED_DOWN) == [{"when": ["binary_sensor.front_door"], "then": [lamp]}]
    assert (await call(hass, "undo", {"change_id": gone.data["change_id"]})).data["ok"]
    assert hass.states.get(eid).state == "on"

    # The same lines hold live: nothing guarded, audible or hidden.
    hass.states.async_set("lock.front_door", "locked")
    lock = {**config, "actions": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}
    assert (await call(hass, "routine", {"op": "suggest", "config": lock, "on": True})).data["saved"] is False


async def test_a_suggestion_never_moves_a_lock_makes_sound_or_reaches_what_isnt_exposed(hass: HomeAssistant, house) -> None:
    await _automations(hass)
    hass.states.async_set("lock.front_door", "locked")
    at = [{"trigger": "time", "at": "07:00:00"}]
    lock = {"alias": "Unlock at 7", "triggers": at, "actions": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}
    res = await call(hass, "routine", {"op": "suggest", "config": lock, "confirmed": True})
    assert res.data["saved"] is False and res.data["guarded"] == ["lock.front_door"]
    lamp = "light.den_lamp"
    async_expose_entity(hass, "conversation", lamp, False)
    hidden = {"alias": "Lamp on at 7", "triggers": at, "actions": [{"action": "light.turn_on", "target": {"entity_id": lamp}}]}
    res = await call(hass, "routine", {"op": "suggest", "config": hidden})
    assert res.data["saved"] is False and res.data["not_exposed"] == [lamp]
    # keep and dismiss only ever touch suggestions
    async_expose_entity(hass, "conversation", lamp, True)
    plain = await call(hass, "routine", {"op": "save", "config": hidden})
    assert "isn't a suggestion" in (await call(hass, "routine", {"op": "dismiss", "id": plain.data["id"]})).data["error"]
    assert hass.states.get(plain.data["entity_id"]) is not None
    assert (await call(hass, "routine", {"op": "delete", "id": plain.data["id"]})).data["ok"]


def _by_id(data: dict) -> dict:
    return {t["id"]: t for r in data["rooms"] for t in [*r["other"], *(t for d in r["devices"] for t in d["things"])]}


async def test_the_house_map_says_how_bright_a_light_is(hass: HomeAssistant, house) -> None:
    hass.states.async_set("light.den_lamp", "on", {"brightness": 64})
    assert _by_id((await call(hass, "house_map")).data)["light.den_lamp"]["brightness_pct"] == 25
    hass.states.async_set("light.den_lamp", "off", {"brightness": None})
    assert "brightness_pct" not in _by_id((await call(hass, "house_map")).data)["light.den_lamp"]


async def test_a_routine_that_asks_a_tv_what_it_cannot_do_is_caught_before_it_is_saved(hass: HomeAssistant, house) -> None:
    from pathlib import Path

    from homeassistant.components.media_player import MediaPlayerEntityFeature as Can
    from homeassistant.setup import async_setup_component

    Path(hass.config.path("configuration.yaml")).write_text("automation: !include automations.yaml\n", encoding="utf-8")
    Path(hass.config.path("automations.yaml")).write_text("[]\n", encoding="utf-8")
    assert await async_setup_component(hass, "automation", {"automation": []})
    tv = "media_player.test_tv"
    config = {"alias": "Music with the lamp", "triggers": [{"trigger": "state", "entity_id": "light.den_lamp", "to": "on"}],
              "actions": [{"if": [{"condition": "state", "entity_id": tv, "state": "off"}],
                           "then": [{"action": "media_player.turn_on", "target": {"entity_id": tv}}]}]}
    hass.states.async_set(tv, "off", {"supported_features": int(Can.TURN_OFF | Can.PLAY_MEDIA)})
    seen = (await call(hass, "routine", {"op": "check", "config": config})).data
    assert seen["cannot"] == [{"id": tv, "action": "media_player.turn_on", "why": "the house can't switch it on"}]
    refused = (await call(hass, "routine", {"op": "save", "config": config})).data
    assert refused["saved"] is False and refused["ok"] is False and "fail when it runs" in refused["why"]
    # A TV that can be woken is asked about only because it makes sound, as before.
    hass.states.async_set(tv, "off", {"supported_features": int(Can.TURN_ON | Can.TURN_OFF)})
    assert "cannot" not in (await call(hass, "routine", {"op": "check", "config": config})).data
    assert (await call(hass, "routine", {"op": "save", "config": config, "confirmed": True})).data["saved"] is True


WARM = {"brightness": 181, "color_mode": "color_temp", "color_temp_kelvin": 2700, "supported_color_modes": ["color_temp"]}


async def _warm_lamp(hass: HomeAssistant) -> list[ServiceCall]:
    """A lamp on at 71% and warm, which forgets its level when it's off, as real ones do."""
    seen: list[ServiceCall] = []

    async def handle(call: ServiceCall) -> None:
        seen.append(call)
        ids = call.data["entity_id"]
        for eid in [ids] if isinstance(ids, str) else ids:
            if call.service == "turn_off":
                hass.states.async_set(eid, "off", {"friendly_name": "Lamp"})
            else:
                given = {k: call.data[k] for k in ("brightness", "color_temp_kelvin") if k in call.data}
                if "brightness_pct" in call.data:
                    given["brightness"] = round(call.data["brightness_pct"] * 255 / 100)
                hass.states.async_set(eid, "on", WARM | {"friendly_name": "Lamp", "brightness": 255} | given)

    hass.services.async_register("light", "turn_on", handle)
    hass.services.async_register("light", "turn_off", handle)
    for eid in ("light.den_lamp", "light.kitchen_island_1"):
        hass.states.async_set(eid, "on", WARM | {"friendly_name": "Lamp"})
    return seen


@pytest.mark.parametrize("by", ["id", "last"])
async def test_undo_puts_a_light_back_exactly_as_it_was(hass: HomeAssistant, house, by: str) -> None:
    """In a test on 2026-12-23 "undo that" brought lights back at full instead of 71%."""
    await _warm_lamp(hass)
    off = await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.den_lamp", "light.kitchen_island_1"]})
    assert hass.states.get("light.den_lamp").state == "off" and off.data["change_id"].startswith("act-")
    back = await call(hass, "undo", {"change_id": off.data["change_id"] if by == "id" else "last"})
    assert back.data["ok"] and [r["brightness_pct"] for r in back.data["results"]] == [71, 71]
    now = hass.states.get("light.den_lamp")
    assert (now.state, now.attributes["brightness"], now.attributes["color_temp_kelvin"]) == ("on", 181, 2700)
    again = await call(hass, "undo", {"change_id": off.data["change_id"]})
    assert again.data["changed"] is False
    assert (await call(hass, "undo", {"change_id": "last"})).error  # there's nothing before it


async def test_undo_last_takes_back_one_step_at_a_time_and_only_from_just_now(hass: HomeAssistant, house, freezer) -> None:
    await _warm_lamp(hass)
    await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lamp"], "data": {"brightness_pct": 20}})
    await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.den_lamp"]})
    await call(hass, "undo", {"change_id": "last"})
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 51
    freezer.tick(3700)
    assert (await call(hass, "undo", {"change_id": "last"})).error  # that was more than an hour ago
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 51


async def test_a_lock_is_never_put_back_by_undo(hass: HomeAssistant, house) -> None:
    hass.states.async_set("lock.front_door", "unlocked", {"friendly_name": "Front door"})
    async_expose_entity(hass, "conversation", "lock.front_door", True)
    calls = async_mock_service(hass, "lock", "lock")
    done = await call(hass, "act", {"action": "lock.lock", "entity_ids": ["lock.front_door"], "confirmed": True})
    assert len(calls) == 1 and "change_id" not in done.data
    assert (await call(hass, "undo", {"change_id": "last"})).error


async def test_who_may_switch_a_light_may_put_it_back_and_nothing_more(hass: HomeAssistant, house) -> None:
    from pytest_homeassistant_custom_component.common import MockUser

    from .conftest import SPEAKER

    await _warm_lamp(hass)
    async_expose_entity(hass, "conversation", "light.den_lamp", True)
    member = MockUser(groups=[await hass.auth.async_get_group("system-users")]).add_to_hass(hass)
    renamed = await call(hass, "registry_edit", {"op": "rename", "target": "light.den_lamp", "value": "Reading lamp"})
    for who in (member.id, SPEAKER):
        await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.den_lamp"]}, user_id=who)
        back = await call(hass, "undo", {"change_id": "last"}, user_id=who)
        assert back.data.get("ok"), back.data
        assert hass.states.get("light.den_lamp").attributes["brightness"] == 181
        assert "administrator" in (await call(hass, "undo", {"change_id": renamed.data["change_id"]}, user_id=who)).data["error"]


async def test_who_switched_what_is_never_written_down(hass: HomeAssistant, house) -> None:
    await _warm_lamp(hass)
    await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.den_lamp"]})
    assert not [c for c in (await call(hass, "changes")).data["changes"] if "act" in str(c)]
