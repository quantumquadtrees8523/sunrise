"""Sunrise sits behind Home Assistant's own permissions: it switches only what's exposed to voice
assistants, a voice speaker can't change the house's setup, and the owner can keep everything
unexposed out of view too (access.py)."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm

from custom_components.sunrise.const import CONF_READ_UNEXPOSED, LLM_API_ID

from .conftest import SPEAKER, call, load_house, setup_integration


@pytest.fixture
async def house(hass: HomeAssistant):
    h = await load_house(hass)
    entry = await setup_integration(hass)
    return entry


def _ids(res: llm.ToolResult) -> set[str]:
    return {t["id"] for r in res.data["rooms"] for d in r["devices"] for t in d["things"]} | \
           {t["id"] for r in res.data["rooms"] for t in r["other"]}


async def test_act_switches_only_what_is_exposed(hass: HomeAssistant, house) -> None:
    calls = async_mock_service(hass, "light", "turn_on")
    async_expose_entity(hass, "conversation", "light.den_lamp", False)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lamp"]})
    row = res.data["results"][0]
    assert row["result"] == "NOT EXPOSED" and "Expose" in row["why"] and calls == []
    # The owner exposes it in Home Assistant: from then on it works, with nothing to change in Sunrise.
    async_expose_entity(hass, "conversation", "light.den_lamp", True)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lamp"]})
    assert res.data["results"][0]["result"] != "NOT EXPOSED" and len(calls) == 1


async def test_act_takes_its_things_only_from_entity_ids(hass: HomeAssistant, house) -> None:
    calls = async_mock_service(hass, "light", "turn_on")
    async_expose_entity(hass, "conversation", "light.den_lamp", False)
    for key in ("entity_id", "area_id", "device_id"):
        res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_ceiling_1"],
                                       "data": {key: "light.den_lamp"}})
        assert res.error and "entity_ids" in res.data["error"]
    assert calls == []


async def test_suggestions_for_a_wrong_id_are_only_exposed_things(hass: HomeAssistant, house) -> None:
    async_mock_service(hass, "light", "turn_on")
    async_expose_entity(hass, "conversation", "light.kitchen_island_1", False)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.kitchen_island_9"]})
    assert "light.kitchen_island_1" not in res.data["results"][0]["nearest"]


async def test_a_voice_speaker_switches_things_but_never_changes_the_setup(hass: HomeAssistant, house) -> None:
    calls = async_mock_service(hass, "switch", "turn_off")
    res = await call(hass, "act", {"action": "switch.turn_off", "entity_ids": ["switch.study_plug"]}, user_id=SPEAKER)
    assert not res.error and len(calls) == 1
    for tool, args in [("registry_edit", {"op": "rename", "target": "switch.study_plug", "value": "Desk plug"}),
                       ("registry_edit", {"op": "disable", "target": "switch.study_plug"}),
                       ("registry_edit", {"op": "hide", "target": "switch.study_plug"}),
                       ("routine", {"op": "save", "config": {"alias": "x", "triggers": [], "actions": []}}),
                       ("backup", {"op": "create"}), ("undo", {"change_id": "c1"}),
                       ("fix_device", {"op": "reload_entry", "target": "x"}), ("discovered", {"op": "accept", "flow_id": "x"})]:
        res = await call(hass, tool, args, user_id=SPEAKER)
        assert res.error and "administrator" in res.data["error"], tool
    plug = er.async_get(hass).async_get("switch.study_plug")
    assert plug.name is None and plug.disabled_by is None and plug.hidden_by is None
    # Looking is still fine from a speaker.
    for tool, args in [("routine", {"op": "list"}), ("backup", {}), ("discovered", {}), ("house_map", {})]:
        assert not (await call(hass, tool, args, user_id=SPEAKER)).error, tool


async def test_the_owner_can_keep_unexposed_things_out_of_view(hass: HomeAssistant, house, monkeypatch) -> None:
    from .test_tools import _network  # noqa: PLC0415

    _network(monkeypatch)  # the plug's address check stays in the test
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    async_expose_entity(hass, "conversation", "sensor.garage_plug_signal_strength", False)
    # By default the read tools see it (diagnosis needs to), read only.
    assert "switch.garage_plug" in _ids(await call(hass, "house_map"))
    diag = await call(hass, "diagnose_device", {"target": "Garage plug"})
    assert len(diag.data["devices"]) == 1 and "Garage plug" in str(diag.data["devices"])
    # The owner says no in Sunrise's options: it's gone from every read, and nothing else is.
    result = await hass.config_entries.options.async_init(house.entry_id)
    assert result["data_schema"]({})[CONF_READ_UNEXPOSED] is True
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_READ_UNEXPOSED: False})
    await hass.async_block_till_done()
    seen = _ids(await call(hass, "house_map", {"everything": True}))
    assert "switch.garage_plug" not in seen and "switch.study_plug" in seen
    diag = await call(hass, "diagnose_device", {"target": "Garage plug"})
    assert diag.data["devices"] == []
    audit = await call(hass, "audit")
    assert "Garage plug" not in str(audit.data) and "Study" in str(audit.data)
    # And back on: it's there again, with no restart.
    result = await hass.config_entries.options.async_init(house.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_READ_UNEXPOSED: True})
    await hass.async_block_till_done()
    assert "switch.garage_plug" in _ids(await call(hass, "house_map"))


async def test_the_speakers_room_is_what_the_lights_means(hass: HomeAssistant, house) -> None:
    devs = dr.async_get(hass)
    sat = next(d for d in devs.devices if d.name == "Voice Satellite 1")
    devs.async_update_device(sat.id, area_id=ar.async_get(hass).async_get_area_by_name("Kitchen").id)
    res = await call(hass, "house_map", user_id=SPEAKER, device_id=sat.id)
    assert res.data["asking_from"] == "Kitchen"
    ctx = llm.LLMContext(platform="assist_pipeline", context=None, language="en", assistant="conversation", device_id=sat.id)
    api = await llm.async_get_api(hass, LLM_API_ID, ctx)
    assert "speaking from a device in Kitchen" in api.api_prompt
    assert "asking_from" not in (await call(hass, "house_map")).data


# --- who is asking: an administrator, a member, a viewer, or nobody signed in ---------------------

async def _household(hass: HomeAssistant):
    """Alex owns the house (an administrator); Robin is a member: signed in, not an administrator."""
    from pytest_homeassistant_custom_component.common import MockUser  # noqa: PLC0415

    alex = MockUser(name="Alex Doe", is_owner=True).add_to_hass(hass)
    robin = await hass.auth.async_create_user("Robin Doe", group_ids=["system-users"])
    return alex, robin


def _switches(hass: HomeAssistant) -> list:
    """light and switch turn_on/turn_off that really change the state, so act can read them back."""
    from homeassistant.core import ServiceCall  # noqa: PLC0415

    done: list = []

    async def handle(c: ServiceCall) -> None:
        done.append(c)
        for eid in c.data["entity_id"]:
            hass.states.async_set(eid, "on" if c.service == "turn_on" else "off", dict(hass.states.get(eid).attributes),
                                  context=c.context)

    for domain in ("light", "switch"):
        for service in ("turn_on", "turn_off"):
            hass.services.async_register(domain, service, handle)
    return done


# Every tool that changes the house's setup or reaches past what's exposed, with a call that would do it.
ADMIN_ONLY = [
    ("registry_edit", {"op": "rename", "target": "switch.study_plug", "value": "Desk plug"}),
    ("registry_edit", {"op": "disable", "target": "switch.study_plug"}), ("registry_edit", {"op": "enable", "target": "switch.study_plug"}),
    ("registry_edit", {"op": "hide", "target": "switch.study_plug"}), ("registry_edit", {"op": "show", "target": "switch.study_plug"}),
    ("routine", {"op": "keep", "id": "suggestion_x"}), ("house_rules", {"op": "add", "words": "Only I do this"}),
    ("house_rules", {"op": "remove", "id": "x"}),
    ("routine", {"op": "suggest", "config": {"alias": "x", "triggers": [], "actions": []}}),
    ("discovered", {}), ("discovered", {"op": "accept", "flow_id": "x", "confirmed": True}),
    ("discovered", {"op": "search"}), ("discovered", {"op": "accept_many", "flow_ids": ["x"], "confirmed": True}),
    ("backup", {}), ("backup", {"op": "create"}), ("undo", {"change_id": "c1"}), ("changes", {}),
    ("update", {}), ("update", {"op": "install", "target": "Sunrise", "confirmed": True}),
    ("fix_device", {"op": "update_host", "target": "x", "host": "10.0.0.9"}), ("diagnose_device", {}),
    ("network_check", {}), ("audit", {}),
    ("skill_update", {"name": "undo", "text": "x", "reason": "r"}), ("behavior_revert", {"commit": "abc"}),
    ("log_run", {"op": "list"}), ("log_run", {"op": "calls"}), ("log_run", {"op": "export"}),
]


async def test_a_member_switches_what_is_exposed_reads_it_back_and_changes_no_setup(hass: HomeAssistant, house) -> None:
    """CON-51: Robin, signed in but not an administrator, asks the cloud agent to switch a light."""
    _alex, robin = await _household(hass)
    done = _switches(hass)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.kitchen_island_1"]}, user_id=robin.id)
    row = res.data["results"][0]
    assert not res.error and row["result"] == "CHECKED" and row["now"] == "on", res.data
    assert done[-1].context.user_id == robin.id  # Home Assistant sees her as the one who did it
    # The same refusals as everyone: a lock still needs her yes in the conversation.
    hass.states.async_set("lock.front_door", "locked", {"friendly_name": "Front door"})
    async_expose_entity(hass, "conversation", "lock.front_door", True)
    unlocks = async_mock_service(hass, "lock", "unlock")
    res = await call(hass, "act", {"action": "lock.unlock", "entity_ids": ["lock.front_door"]}, user_id=robin.id)
    assert res.data["results"][0]["result"] == "REFUSED" and unlocks == []
    await call(hass, "act", {"action": "lock.unlock", "entity_ids": ["lock.front_door"], "confirmed": True}, user_id=robin.id)
    assert len(unlocks) == 1
    # An action Home Assistant keeps for administrators stays theirs, even on an exposed thing.
    res = await call(hass, "act", {"action": "homeassistant.reload_config_entry", "entity_ids": ["switch.study_plug"]},
                     user_id=robin.id)
    assert res.data["results"][0]["result"] == "NOT ALLOWED" and "administrator" in res.data["results"][0]["why"]
    # Every setup change, and every look past what's exposed, needs an administrator.
    for tool, args in ADMIN_ONLY:
        res = await call(hass, tool, args, user_id=robin.id)
        assert res.error and "administrator" in res.data["error"], (tool, args, res.data)
    plug = er.async_get(hass).async_get("switch.study_plug")
    assert plug.name is None and plug.disabled_by is None and plug.hidden_by is None
    # Reading the skills and memory, and logging the run, are hers too.
    for tool, args in [("list_skills", {}), ("get_skill", {"name": "undo"}), ("memory_list", {}), ("behavior_log", {}),
                       ("log_run", {"skill": "undo", "outcome": "ok", "checks": {}})]:
        assert not (await call(hass, tool, args, user_id=robin.id)).error, tool
    # The agent is told who's asking, so it says plainly what needs an administrator.
    ctx = llm.LLMContext(platform="console", context=__import__("homeassistant.core").core.Context(user_id=robin.id),
                         language="en", assistant="conversation", device_id=None)
    assert "member of the household, not an administrator" in (await llm.async_get_api(hass, LLM_API_ID, ctx)).api_prompt


async def test_a_member_never_reaches_a_thing_that_is_not_exposed(hass: HomeAssistant, house) -> None:
    _alex, robin = await _household(hass)
    done = _switches(hass)
    async_expose_entity(hass, "conversation", "light.den_lamp", False)
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    for action, ids in [("light.turn_on", ["light.den_lamp"]), ("homeassistant.turn_on", ["light.den_lamp"]),
                        ("switch.turn_off", ["switch.garage_plug", "switch.study_plug"])]:
        res = await call(hass, "act", {"action": action, "entity_ids": ids}, user_id=robin.id)
        rows = {r["id"]: r["result"] for r in res.data["results"]}
        assert rows["light.den_lamp" if "light.den_lamp" in ids else "switch.garage_plug"] == "NOT EXPOSED", rows
    assert [c.data["entity_id"] for c in done] == [["switch.study_plug"]]  # only the exposed one ran
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lampp"]}, user_id=robin.id)
    assert "light.den_lamp" not in res.data["results"][0]["nearest"]
    # She doesn't see it either, though Sunrise's option lets an administrator's tools look at unexposed things.
    hers, theirs = _ids(await call(hass, "house_map", {"everything": True}, user_id=robin.id)), _ids(await call(hass, "house_map"))
    assert "light.den_lamp" not in hers and "switch.garage_plug" not in hers and "switch.study_plug" in hers
    assert {"light.den_lamp", "switch.garage_plug"} <= theirs
    # Exposed again by the owner: hers to switch, with nothing to change in Sunrise.
    async_expose_entity(hass, "conversation", "light.den_lamp", True)
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lamp"]}, user_id=robin.id)
    assert res.data["results"][0]["result"] == "CHECKED"


async def test_a_member_keeps_her_own_notes_and_the_households_never_anothers(hass: HomeAssistant, house) -> None:
    alex, robin = await _household(hass)
    for name in ("reply-style-robin.md", "people/robin/music.md", "house.md", "log.md"):
        res = await call(hass, "memory_write", {"name": name, "text": "# Note\n2026-11-28: a fact.", "reason": "she said"},
                         user_id=robin.id)
        assert res.data.get("commit"), (name, res.data)
    for name in ("owner.md", "reply-style.md", "reply-style-alex.md", "people/alex/notes.md"):
        res = await call(hass, "memory_write", {"name": name, "text": "# Note\nx", "reason": "r"}, user_id=robin.id)
        assert res.data["ok"] is False and "Alex Doe's notes" in res.data["error"], (name, res.data)
        assert "reply-style-robin.md" in res.data["error"]
    # Alex (an administrator) writes his; Robin can't delete it, and can delete her own.
    assert (await call(hass, "memory_write", {"name": "owner.md", "text": "# Owner\nx", "reason": "r"}, user_id=alex.id)).data["commit"]
    assert "Alex Doe's notes" in (await call(hass, "memory_delete", {"name": "owner.md", "reason": "r"}, user_id=robin.id)).data["error"]
    assert (await call(hass, "memory_delete", {"name": "reply-style-robin.md", "reason": "r"}, user_id=robin.id)).data["commit"]
    assert "Owner" in (await call(hass, "memory_read", {"name": "owner.md"}, user_id=robin.id)).data["text"]


async def test_a_read_only_or_an_unknown_account_looks_at_what_is_exposed_and_changes_nothing(
        hass: HomeAssistant, house, hass_read_only_user) -> None:
    done = _switches(hass)
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    nobody = "0123456789abcdef"  # a user id Home Assistant doesn't know (a deleted account)
    for who in (hass_read_only_user.id, nobody):
        res = await call(hass, "act", {"action": "switch.turn_off", "entity_ids": ["switch.study_plug"]}, user_id=who)
        assert res.data["results"][0]["result"] == "NOT ALLOWED", res.data
        seen = _ids(await call(hass, "house_map", user_id=who))
        assert "switch.study_plug" in seen and "switch.garage_plug" not in seen
        assert not (await call(hass, "get_skill", {"name": "undo"}, user_id=who)).error
        for tool, args in [*ADMIN_ONLY, ("memory_write", {"name": "log.md", "text": "x", "reason": "r"}),
                           ("memory_read", {"name": "owner.md"}), ("usage", {}), ("log_run", {"outcome": "x"})]:
            res = await call(hass, tool, args, user_id=who)
            assert res.error and "can only look" in res.data["error"], (tool, res.data)
    assert done == []
    ctx = llm.LLMContext(platform="console", context=__import__("homeassistant.core").core.Context(user_id=hass_read_only_user.id),
                         language="en", assistant="conversation", device_id=None)
    assert "can only look" in (await llm.async_get_api(hass, LLM_API_ID, ctx)).api_prompt


async def test_an_administrator_does_everything_and_nobody_signed_in_only_switches(hass: HomeAssistant, house, monkeypatch) -> None:
    from .test_tools import _network  # noqa: PLC0415

    _network(monkeypatch)  # diagnosis's address checks stay in the test
    alex, _robin = await _household(hass)
    _switches(hass)
    async_expose_entity(hass, "conversation", "light.den_lamp", False)
    res = await call(hass, "act", {"action": "switch.turn_off", "entity_ids": ["switch.study_plug"]}, user_id=alex.id)
    assert res.data["results"][0]["result"] == "CHECKED"
    assert (await call(hass, "act", {"action": "light.turn_on", "entity_ids": ["light.den_lamp"]},
                       user_id=alex.id)).data["results"][0]["result"] == "NOT EXPOSED"  # exposure binds everyone
    renamed = await call(hass, "registry_edit", {"op": "rename", "target": "switch.study_plug", "value": "Desk plug"}, user_id=alex.id)
    assert renamed.data["ok"] and er.async_get(hass).async_get("switch.study_plug").name == "Desk plug"
    for tool, args in [("changes", {}), ("routine", {"op": "list"}), ("backup", {}), ("diagnose_device", {"target": "Desk plug"}),
                       ("log_run", {"op": "calls"})]:
        res = await call(hass, tool, args, user_id=alex.id)
        assert "administrator" not in str(res.data.get("error", "")), (tool, res.data)
    assert "light.den_lamp" in _ids(await call(hass, "house_map", user_id=alex.id))  # the option's default: look at all
    # Nobody signed in (a voice speaker): switches what's exposed, changes no setup.
    res = await call(hass, "act", {"action": "switch.turn_on", "entity_ids": ["switch.study_plug"]}, user_id=SPEAKER)
    assert res.data["results"][0]["result"] == "CHECKED"
    assert "administrator" in (await call(hass, "registry_edit", {"op": "rename", "target": "switch.study_plug", "value": "x"},
                                          user_id=SPEAKER)).data["error"]


async def test_a_member_switches_a_real_entity_through_home_assistants_own_permission_check(
        hass: HomeAssistant, house, hass_read_only_user) -> None:
    """No stand-in service: input_boolean's own turn_on checks the caller's permission, as Assist's calls are."""
    from homeassistant.setup import async_setup_component  # noqa: PLC0415

    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"guest_mode": {"name": "Guest mode"}}})
    async_expose_entity(hass, "conversation", "input_boolean.guest_mode", True)
    _alex, robin = await _household(hass)
    res = await call(hass, "act", {"action": "input_boolean.turn_on", "entity_ids": ["input_boolean.guest_mode"]}, user_id=robin.id)
    assert res.data["results"][0]["result"] == "CHECKED" and hass.states.get("input_boolean.guest_mode").state == "on"
    assert hass.states.get("input_boolean.guest_mode").context.user_id == robin.id
    res = await call(hass, "act", {"action": "input_boolean.turn_off", "entity_ids": ["input_boolean.guest_mode"]},
                     user_id=hass_read_only_user.id)
    assert res.data["results"][0]["result"] == "NOT ALLOWED" and hass.states.get("input_boolean.guest_mode").state == "on"
