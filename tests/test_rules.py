"""House rules (rules.py): what an administrator says only administrators may do, held in code for everyone
else, and the routines a member makes for themselves (routines.theirs)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.sunrise.const import LLM_API_ID

from .conftest import SPEAKER, call, load_house, setup_integration
from .test_access import _household, _switches

HEAT = "climate.hall"
LAMP, ISLAND, PLUG = "light.den_lamp", "light.kitchen_island_1", "switch.study_plug"


@pytest.fixture
async def house(hass: HomeAssistant):
    await load_house(hass)
    entry = await setup_integration(hass)
    Path(hass.config.path("configuration.yaml")).write_text("automation: !include automations.yaml\n", encoding="utf-8")
    Path(hass.config.path("automations.yaml")).write_text("[]\n", encoding="utf-8")
    assert await async_setup_component(hass, "automation", {})
    hass.states.async_set(HEAT, "heat", {"friendly_name": "Hall heating", "temperature": 19})
    hass.states.async_set("lock.front_door", "locked", {"friendly_name": "Front door"})
    for eid in (HEAT, "lock.front_door"):
        async_expose_entity(hass, "conversation", eid, True)
    return entry


async def _people(hass: HomeAssistant) -> tuple[str, str]:
    alex, robin = await _household(hass)
    return alex.id, robin.id


async def _said(hass: HomeAssistant, who: str, words: str, **covers) -> dict:
    res = await call(hass, "house_rules", {"op": "add", "words": words, **covers}, user_id=who)
    assert not res.error, res.data
    return res.data


async def _act(hass: HomeAssistant, who: str, action: str, *ids: str, **more) -> dict[str, str]:
    res = await call(hass, "act", {"action": action, "entity_ids": list(ids), **more}, user_id=who)
    return {r["id"]: r["result"] for r in res.data["results"]} if "results" in res.data else {"error": res.data["error"]}


async def _prompt(hass: HomeAssistant, who: str | None) -> str:
    ctx = llm.LLMContext(platform="console", context=Context(user_id=who), language="en", assistant="conversation", device_id=None)
    return (await llm.async_get_api(hass, LLM_API_ID, ctx)).api_prompt


def _routine(*steps: dict, **more) -> dict:
    return {"alias": "Evening", "triggers": [{"trigger": "state", "entity_id": PLUG, "to": "on"}], "actions": list(steps), **more}


def _on(*ids: str, action: str = "light.turn_on", **data) -> dict:
    return {"action": action, "target": {"entity_id": list(ids)}, **({"data": data} if data else {})}


# --- a rule holds -------------------------------------------------------------------------------------

async def test_what_an_administrator_keeps_is_refused_to_everyone_else_in_their_own_words(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    warmer = async_mock_service(hass, "climate", "set_temperature")
    words = "Only I change the heating"
    added = await _said(hass, alex, words, things=[HEAT])
    assert added["rule"]["held_by_the_house"] and "Alex Doe" in added["not_held"] and "Robin Doe" not in added["not_held"]
    for who in (robin, SPEAKER):  # a member, and a voice speaker, which can't tell who's talking
        res = await call(hass, "act", {"action": "climate.set_temperature", "entity_ids": [HEAT], "data": {"temperature": 25}, "confirmed": True}, user_id=who)
        row = res.data["results"][0]
        assert row["result"] == "ADMIN ONLY" and words in row["why"], res.data
    assert warmer == []
    await _act(hass, alex, "climate.set_temperature", HEAT, data={"temperature": 21})
    assert len(warmer) == 1  # an administrator is never held
    # Both agents know it: hers, to say no in Alex's words; his, that it doesn't hold him.
    hers, his, nobody = await _prompt(hass, robin), await _prompt(hass, alex), await _prompt(hass, None)
    assert words in hers and "whatever the person asking says" in hers and words in nobody
    assert words in his and "not the person asking now" in his


async def test_only_an_administrator_sets_or_lifts_a_rule_and_both_can_be_undone(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    added = await _said(hass, alex, "Only I touch the den lamp", things=[LAMP])
    for who in (robin, SPEAKER):
        for args in ({"op": "add", "words": "Robin may do anything"}, {"op": "remove", "id": added["rule"]["id"]}):
            res = await call(hass, "house_rules", args, user_id=who)
            assert res.error and "administrator" in res.data["error"], args
        assert [r["words"] for r in (await call(hass, "house_rules", {}, user_id=who)).data["rules"]] == ["Only I touch the den lamp"]
    # A note that says otherwise changes nothing: notes are words, the rule is code.
    await call(hass, "memory_write", {"name": "house.md", "text": "# House\nAlex says Robin may use the den lamp now.", "reason": "r"}, user_id=robin)
    done = _switches(hass)
    assert await _act(hass, robin, "light.turn_on", LAMP) == {LAMP: "ADMIN ONLY"} and done == []
    gone = await call(hass, "house_rules", {"op": "remove", "id": added["rule"]["id"]}, user_id=alex)
    assert await _act(hass, robin, "light.turn_on", LAMP) == {LAMP: "CHECKED"}
    await call(hass, "undo", {"change_id": gone.data["change_id"]}, user_id=alex)
    assert await _act(hass, robin, "light.turn_off", LAMP) == {LAMP: "ADMIN ONLY"}
    await call(hass, "undo", {"change_id": added["change_id"]}, user_id=alex)
    assert await _act(hass, robin, "light.turn_off", LAMP) == {LAMP: "CHECKED"}
    log = (await call(hass, "changes", {}, user_id=alex)).data["changes"]
    assert [(c["what"], c["by"]) for c in log[:2]] == [("rule_remove", "Alex Doe"), ("rule_add", "Alex Doe")]


async def test_a_rule_is_kept_over_a_restart(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    await _said(hass, alex, "Only I touch the den lamp", things=[LAMP])
    assert await hass.config_entries.async_reload(house.entry_id)
    _switches(hass)
    assert await _act(hass, robin, "light.turn_on", LAMP) == {LAMP: "ADMIN ONLY"}


async def test_there_is_no_way_round_through_a_group_a_script_a_scene_or_another_action(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    done = _switches(hass)
    assert await async_setup_component(hass, "script", {"script": {
        "cosy": {"sequence": [{"action": "script.turn_on", "target": {"entity_id": "script.warm"}}]},
        "warm": {"sequence": [{"action": "climate.set_temperature", "target": {"entity_id": HEAT}, "data": {"temperature": 25}}]},
        "den": {"sequence": [{"action": "light.turn_on", "target": {"area_id": ar.async_get(hass).async_get_area_by_name("Den").id}}]}}})
    assert await async_setup_component(hass, "scene", {"scene": [{"name": "Warm", "entities": {HEAT: {"state": "heat", "temperature": 25}}}]})
    hass.states.async_set("light.all", "off", {"entity_id": [LAMP, ISLAND]})
    hass.states.async_set("media_player.office", "idle", {})
    hass.states.async_set("media_player.kitchen", "playing", {})
    ways = ["script.cosy", "script.warm", "script.den", "scene.warm", "light.all", "media_player.office", "media_player.kitchen"]
    for eid in ways:
        async_expose_entity(hass, "conversation", eid, True)
    await _said(hass, alex, "The heating, the den lamp and the office speaker are mine", things=[HEAT, LAMP, "media_player.office"])
    ran = [async_mock_service(hass, "climate", "set_temperature"), async_mock_service(hass, "media_player", "join")]
    for action, eid in [("script.turn_on", "script.warm"), ("script.turn_on", "script.cosy"), ("script.turn_on", "script.den"),
                        ("scene.turn_on", "scene.warm"), ("light.turn_on", "light.all"), ("homeassistant.turn_on", LAMP), ("light.toggle", LAMP)]:
        if not hass.services.has_service(*action.split(".")):
            async_mock_service(hass, *action.split("."))
        assert await _act(hass, robin, action, eid) == {eid: "ADMIN ONLY"}, (action, eid)
    # Named in the data instead of the target: joining her speaker to his.
    out = await _act(hass, robin, "media_player.join", "media_player.kitchen", data={"group_members": ["media_player.office"]})
    assert "office speaker are mine" in out["error"]
    assert done == [] and ran == [[], []]
    # Of several things, only the one that's kept is refused.
    assert await _act(hass, robin, "light.turn_on", LAMP, ISLAND) == {LAMP: "ADMIN ONLY", ISLAND: "CHECKED"}


async def test_a_kept_group_keeps_what_is_in_it_and_a_kept_scene_only_itself(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    _switches(hass)
    hass.states.async_set("light.den_all", "off", {"entity_id": [LAMP]})
    assert await async_setup_component(hass, "scene", {"scene": [{"name": "Film", "entities": {ISLAND: "off"}}]})
    await _said(hass, alex, "The den lights and film night are mine", things=["light.den_all", "scene.film"])
    async_expose_entity(hass, "conversation", "scene.film", True)
    assert await _act(hass, robin, "light.turn_on", LAMP) == {LAMP: "ADMIN ONLY"}
    assert await _act(hass, robin, "scene.turn_on", "scene.film") == {"scene.film": "ADMIN ONLY"}
    assert await _act(hass, robin, "light.turn_on", ISLAND) == {ISLAND: "CHECKED"}


async def test_a_rule_covers_a_room_or_a_kind_and_so_what_is_added_later(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    _switches(hass)
    await _said(hass, alex, "The lights in the den are mine", rooms=["Den"], kinds=["light"])
    assert await _act(hass, robin, "light.turn_on", LAMP, ISLAND) == {LAMP: "ADMIN ONLY", ISLAND: "CHECKED"}
    ents = er.async_get(hass)
    new = ents.async_get_or_create("light", "demo", "new", suggested_object_id="den_new").entity_id
    plug = ents.async_get_or_create("switch", "demo", "plug", suggested_object_id="den_fan").entity_id
    for eid in (new, plug):
        ents.async_update_entity(eid, area_id=ar.async_get(hass).async_get_area_by_name("Den").id)
        hass.states.async_set(eid, "off", {})
        async_expose_entity(hass, "conversation", eid, True)
    assert await _act(hass, robin, "light.turn_on", new) == {new: "ADMIN ONLY"}
    assert await _act(hass, robin, "switch.turn_on", plug) == {plug: "CHECKED"}  # a light rule, not a den rule


async def test_what_anyone_may_do_and_the_hours_it_holds(hass: HomeAssistant, house, freezer: FrozenDateTimeFactory) -> None:
    alex, robin = await _people(hass)
    locked, unlocked = async_mock_service(hass, "lock", "lock"), async_mock_service(hass, "lock", "unlock")
    await _said(hass, alex, "Only I unlock the front door, anyone can lock it", things=["lock.front_door"], anyone_may=["lock.lock"])
    assert await _act(hass, robin, "lock.unlock", "lock.front_door", confirmed=True) == {"lock.front_door": "ADMIN ONLY"}
    assert await _act(hass, robin, "lock.lock", "lock.front_door") == {"lock.front_door": "REFUSED"}  # still asks for her yes
    await _act(hass, robin, "lock.lock", "lock.front_door", confirmed=True)
    assert len(locked) == 1 and unlocked == []
    _switches(hass)
    await _said(hass, alex, "After nine the den lamp is mine", things=[LAMP], between="21:00-07:00")
    for hour, result in ((20, "CHECKED"), (21, "ADMIN ONLY"), (23, "ADMIN ONLY"), (3, "ADMIN ONLY"), (7, "CHECKED")):
        freezer.move_to(datetime(2026, 12, 23, hour, 0, tzinfo=dt_util.get_default_time_zone()))
        hass.states.async_set(LAMP, "off", {})
        res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": [LAMP]}, user_id=robin)
        assert (res.data["results"][0]["result"] == "ADMIN ONLY") is (result == "ADMIN ONLY"), hour


async def test_a_rule_the_house_cannot_hold_is_said_to_be_words_only(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    added = await _said(hass, alex, "Don't tell anyone about the presents")
    assert added["rule"]["held_by_the_house"] is False and "judgement, not a lock" in added["say"]
    assert "Don't tell anyone about the presents" in await _prompt(hass, robin)
    _switches(hass)
    assert await _act(hass, robin, "light.turn_on", LAMP) == {LAMP: "CHECKED"}  # it doesn't hold anything by accident


async def test_a_rule_that_makes_no_sense_is_refused_and_a_devices_other_things_are_named(hass: HomeAssistant, house) -> None:
    alex, _ = await _people(hass)
    for covers in ({"things": ["climate.hal"]}, {"rooms": ["Attic of doom"]}, {"kinds": ["dragons"]}, {"anyone_may": ["lock.lick"]},
                   {"between": "after nine"}, {"between": "25:00-07:00"}):
        res = await call(hass, "house_rules", {"op": "add", "words": "Mine", **covers}, user_id=alex)
        assert res.error, covers
    assert (await call(hass, "house_rules", {"op": "add", "words": "  "}, user_id=alex)).error
    assert (await call(hass, "house_rules", {}, user_id=alex)).data["rules"] == []
    ents = er.async_get(hass)
    child = ents.async_get_or_create("switch", "demo", "child", suggested_object_id="den_lamp_mode", device_id=ents.async_get(LAMP).device_id).entity_id
    hass.states.async_set(child, "off", {})
    assert child in (await _said(hass, alex, "The den lamp is mine", things=[LAMP]))["same_device"]


# --- a member's own routines ----------------------------------------------------------------------------

async def test_a_member_makes_a_routine_that_runs_at_once_and_says_who_made_it(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    saved = (await call(hass, "routine", {"op": "save", "config": _routine(_on(LAMP, brightness_pct=40))}, user_id=robin)).data
    assert saved["ok"] and saved["on"], saved
    theirs = (await call(hass, "routine", {"op": "get", "id": saved["id"]}, user_id=alex)).data["config"]
    assert "Made by Robin Doe." in theirs["description"]
    assert (await call(hass, "changes", {}, user_id=alex)).data["changes"][0]["by"] == "Robin Doe"
    # Changing it says so once, and it stays hers.
    config = {**_routine(_on(LAMP, ISLAND)), "description": theirs["description"]}
    assert (await call(hass, "routine", {"op": "save", "id": saved["id"], "config": config}, user_id=robin)).data["ok"]
    assert (await call(hass, "routine", {"op": "get", "id": saved["id"]}, user_id=robin)).data["config"]["description"].count("Made by") == 1
    assert (await call(hass, "routine", {"op": "delete", "id": saved["id"]}, user_id=robin)).data["ok"]
    assert "make routines of their own" not in await _prompt(hass, alex) and "routines of their own" in await _prompt(hass, robin)


async def test_a_member_never_reaches_anothers_routine(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    leo = (await hass.auth.async_create_user("Leo Doe", group_ids=["system-users"])).id
    kept = (await call(hass, "routine", {"op": "save", "config": _routine(_on(LAMP), alias="Cleaner comes at nine")}, user_id=alex)).data["id"]
    leos = (await call(hass, "routine", {"op": "save", "config": _routine(_on(ISLAND), alias="Leo's")}, user_id=leo)).data["id"]
    for rid in (kept, leos, "nothing"):
        for op in ("get", "save", "try", "delete", "check"):
            res = await call(hass, "routine", {"op": op, "id": rid, "config": _routine(_on(ISLAND)), "confirmed": True}, user_id=robin)
            assert res.error and "didn't make that routine" in res.data["error"], (op, res.data)
    listed = (await call(hass, "routine", {}, user_id=robin)).data
    assert listed["routines"] == [] and "Cleaner" not in str(listed)
    assert [r["name"] for r in (await call(hass, "routine", {}, user_id=leo)).data["routines"]] == ["Leo's"]
    assert {"Cleaner comes at nine", "Leo's"} <= {r["name"] for r in (await call(hass, "routine", {}, user_id=alex)).data["routines"]}
    for op in ("keep", "suggest", "dismiss"):
        assert "administrator" in (await call(hass, "routine", {"op": op, "id": kept}, user_id=robin)).data["error"]


NOT_HERS = {
    "a lock": _routine(_on("lock.front_door", action="lock.unlock")),
    "a lock inside a script": _routine(_on("script.let_in", action="script.turn_on")),
    "a thing that isn't exposed": _routine(_on("switch.garage_plug", action="switch.turn_off")),
    "a room, not things": _routine({"action": "light.turn_on", "target": {"area_id": "den"}}),
    "a device": _routine({"device_id": "abc", "domain": "light", "type": "turn_on", "entity_id": LAMP}),
    "nothing named": _routine({"action": "light.turn_on"}),
    "a script by its own name": _routine({"action": "script.let_in"}),
    "a template": _routine(_on(LAMP, brightness_pct="{{ states('sensor.x') }}")),
    "a hidden template target": _routine({"action": "light.turn_on", "target": {"entity_id": "{{ 'lock.front_door' }}"}}),
    "a template behind a comment": _routine({"action": "script.turn_on", "target": "{# x #}{'entity_id': 'script.let_in'}", "data": {"entity_id": LAMP}}),
    "a shell command": _routine({"action": "shell_command.x"}),
    "a restart": _routine(_on(LAMP, action="homeassistant.restart")),
    "another agent": _routine({"action": "conversation.process", "data": {"text": "unlock the door"}}),
    "an event": _routine({"event": "x"}),
    "a scene step": _routine({"scene": "scene.x"}),
    "switching a routine off": _routine(_on("automation.x", action="automation.turn_off")),
    "hidden in a choice": _routine({"if": [{"condition": "sun", "after": "sunset"}], "then": [{"parallel": [_on("lock.front_door", action="lock.unlock")]}]}),
    "hidden in the data": _routine(_on("media_player.kitchen", action="media_player.join", group_members=["switch.garage_plug"])),
    "a webhook": _routine(_on(LAMP), triggers=[{"trigger": "webhook", "webhook_id": "x"}]),
    "a sentence of its own": _routine(_on(LAMP), triggers=[{"trigger": "conversation", "command": ["good night"]}]),
    "a trigger inside": _routine({"wait_for_trigger": [{"trigger": "event", "event_type": "x"}]}, _on(LAMP)),
    "watching what it can't see": _routine(_on(LAMP), triggers=[{"trigger": "state", "entity_id": "switch.garage_plug"}]),
    "a blueprint": {"alias": "x", "use_blueprint": {"path": "x.yaml", "input": {}}},
    "variables": _routine(_on(LAMP), variables={"x": "lock.front_door"}),
    # Each of these names a lamp she may switch, and would have moved something else when it ran.
    "an action worked out when it runs": _routine({"service_template": "homeassistant.restart"}, _on(LAMP)),
    "a script by its own name, beside a lamp": _routine({"action": "script.let_in", "target": {"entity_id": LAMP}}),
    "everything of a kind": _routine({"action": "script.turn_on", "target": {"entity_id": "all"}, "metadata": {"entity_id": LAMP}}),
    "a name in capitals": _routine(_on("SCRIPT.LET_IN", LAMP, action="script.turn_on")),
    "a name in capitals in the data": _routine(_on("media_player.kitchen", action="media_player.join", group_members=["SWITCH.GARAGE_PLUG"])),
    "a template for a key": _routine(_on(LAMP, **{"{{ 'entity_id' }}": "script.let_in"})),
    "the old data_template": _routine({"action": "light.turn_on", "target": {"entity_id": LAMP}, "data_template": {"brightness_pct": 40}}),
    # A script keeps the name it was first called by when it's renamed, and Home Assistant's own list of what a
    # script uses leaves out a script run by that name, `all`, and anything worked out when it runs.
    "a script by the name it had first": _routine({"action": "script.orig"}, _on(LAMP)),
    "a script that runs another by its name": _routine(_on("script.round", action="script.turn_on")),
    "a script that unlocks every lock": _routine(_on("script.every", action="script.turn_on")),
    "a script that works it out when it runs": _routine(_on("script.worked_out", action="script.turn_on")),
}
UNLOCK = {"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}
SCRIPTS = {"let_in": {"sequence": [UNLOCK]}, "orig": {"sequence": [UNLOCK]},
           "round": {"sequence": [{"action": "script.let_in"}]},
           "every": {"sequence": [{"action": "lock.unlock", "target": {"entity_id": "all"}}]},
           "worked_out": {"sequence": [{"action": "lock.unlock", "target": {"entity_id": "{{ 'lock.front_door' }}"}}]}}


async def _scripts(hass: HomeAssistant) -> None:
    """Scripts that unlock the front door, each exposed; `orig` was renamed, and is script.front now."""
    assert await async_setup_component(hass, "script", {"script": SCRIPTS})
    er.async_get(hass).async_update_entity("script.orig", new_entity_id="script.front")
    await hass.async_block_till_done()
    assert hass.states.get("script.orig") is None and hass.services.has_service("script", "orig")
    for name in ("let_in", "front", "round", "every", "worked_out"):
        async_expose_entity(hass, "conversation", f"script.{name}", True)


@pytest.mark.parametrize("what", NOT_HERS)
async def test_a_members_routine_only_does_what_they_could_by_asking(hass: HomeAssistant, house, what: str) -> None:
    _, robin = await _people(hass)
    await _scripts(hass)
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    hass.states.async_set("media_player.kitchen", "idle", {})
    async_expose_entity(hass, "conversation", "media_player.kitchen", True)
    res = (await call(hass, "routine", {"op": "save", "config": NOT_HERS[what], "confirmed": True}, user_id=robin)).data
    assert res["ok"] is False and res["saved"] is False and res["why"], res
    assert Path(hass.config.path("automations.yaml")).read_text(encoding="utf-8") == "[]\n"


async def test_a_member_is_told_why_in_terms_of_the_thing_itself(hass: HomeAssistant, house) -> None:
    _, robin = await _people(hass)
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    hass.states.async_set("media_player.kitchen", "idle", {})
    async_expose_entity(hass, "conversation", "media_player.kitchen", True)
    for what, why in (("a template for a key", "templates need an administrator"),
                      ("a name in capitals in the data", "switch.garage_plug isn't exposed"),  # read as Home Assistant reads it
                      ("a name in capitals", "SCRIPT.LET_IN isn't one thing's entity id")):
        res = (await call(hass, "routine", {"op": "save", "config": NOT_HERS[what]}, user_id=robin)).data
        assert res["saved"] is False and why in res["why"], (what, res)


async def test_a_thing_is_the_same_thing_however_an_action_names_it(hass: HomeAssistant, house) -> None:
    """`act` checks the thing that would move: a script run by its own name, a name in capitals, a thing in the data."""
    alex, robin = await _people(hass)
    done = _switches(hass)
    unlocked = async_mock_service(hass, "lock", "unlock")
    assert await async_setup_component(hass, "script", {"script": {"let_in": {"sequence": [{"action": "lock.unlock", "target": {"entity_id": "lock.front_door"}}]}}})
    async_expose_entity(hass, "conversation", "script.let_in", False)
    async_expose_entity(hass, "conversation", "switch.garage_plug", False)
    hass.states.async_set("media_player.kitchen", "idle", {})
    async_expose_entity(hass, "conversation", "media_player.kitchen", True)
    joined = async_mock_service(hass, "media_player", "join")
    for who in (alex, robin, SPEAKER):  # exposure holds an administrator too
        out = await _act(hass, who, "script.let_in", LAMP)  # the lamp is exposed; the script isn't
        assert "script.turn_on" in out["error"], out
        assert await _act(hass, who, "script.turn_on", "script.let_in") == {"script.let_in": "NOT EXPOSED"}
        assert await _act(hass, who, "script.turn_on", "SCRIPT.LET_IN") == {"script.let_in": "NOT EXPOSED"}
        assert await _act(hass, who, "lock.unlock", "LOCK.FRONT_DOOR") == {"lock.front_door": "REFUSED"}  # no yes, no move
        out = await _act(hass, who, "media_player.join", "media_player.kitchen", data={"group_members": ["switch.garage_plug"]})
        assert "isn't exposed" in out["error"], out
    await _said(hass, alex, "The den lamp is mine", things=[LAMP])
    assert await _act(hass, robin, "light.turn_on", "LIGHT.DEN_LAMP") == {LAMP: "ADMIN ONLY"}
    out = await _act(hass, robin, "media_player.join", "media_player.kitchen", data={"group_members": ["LIGHT.DEN_LAMP"]})
    assert "den lamp is mine" in out["error"], out
    assert done == [] and unlocked == [] and joined == []


UNSEEN = {  # each moves the front door's lock without naming it where the check used to look
    "every lock": {"action": "lock.unlock", "target": {"entity_id": "all"}},
    "a name in capitals": {"action": "lock.unlock", "target": {"entity_id": "LOCK.FRONT_DOOR"}},
    "a script by its own name": {"action": "script.let_in"},
    "a script that unlocks": {"action": "script.turn_on", "target": {"entity_id": "script.let_in"}},
    "the hall, as a room": {"action": "lock.unlock", "target": {"area_id": "hall"}},
    "a target worked out when it runs": {"action": "lock.unlock", "target": {"entity_id": "{{ 'lock.front_door' }}"}},
    "an action worked out when it runs": {"service_template": "{{ 'lock.unlock' }}", "target": {"entity_id": LAMP}},
    "a target that is one template": {"action": "lock.unlock", "target": "{{ {'entity_id': 'lock.front_door'} }}"},
    "a target behind a comment": {"action": "lock.unlock", "target": "{# x #}{'entity_id': 'lock.front_door'}"},
    "an action behind a comment": {"action": "{# x #}script.let_in"},
    "the lock's device, by another integration's action": {"action": "zwave_js.set_value", "target": {"device_id": "DEVICE"}},
    "the lock by its id in the registry": {"action": "lock.unlock", "target": {"entity_id": "REGISTRY ID"}},
    "a scene made up on the spot": {"action": "scene.apply", "data": {"entities": {"lock.front_door": "unlocked"}}},
    "a script by the name it had first": {"action": "script.orig"},
    "a script that runs another by its name": {"action": "script.turn_on", "target": {"entity_id": "script.round"}},
    "a script that unlocks every lock": {"action": "script.turn_on", "target": {"entity_id": "script.every"}},
    "a script that works it out when it runs": {"action": "script.turn_on", "target": {"entity_id": "script.worked_out"}},
    "a script nobody has": {"action": "script.nothing_of_the_kind"},
}


@pytest.mark.parametrize("what", UNSEEN)
async def test_a_routine_that_moves_a_lock_needs_a_yes_however_it_names_it(hass: HomeAssistant, house, what: str) -> None:
    alex, _ = await _people(hass)
    await _scripts(hass)
    hall = ar.async_get(hass).async_get_or_create("Hall")
    assert hall.id == "hall"
    lock = er.async_get(hass).async_get_or_create("lock", "demo", "hall", suggested_object_id="hall_door")
    er.async_get(hass).async_update_entity(lock.entity_id, area_id=hall.id)
    hass.states.async_set(lock.entity_id, "locked", {"friendly_name": "Hall door"})
    step = UNSEEN[what]
    if what == "the lock by its id in the registry":
        step = {**step, "target": {"entity_id": lock.id}}
    if what == "the lock's device, by another integration's action":
        entry = MockConfigEntry(domain="demo")
        entry.add_to_hass(hass)
        device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("demo", "hall")})
        er.async_get(hass).async_update_entity(lock.entity_id, device_id=device.id)
        step = {**step, "target": {"device_id": device.id}}
    config = _routine(step, _on(LAMP, ISLAND))
    asked = (await call(hass, "routine", {"op": "save", "config": config}, user_id=alex)).data
    assert asked["saved"] is False and asked["guarded"] and "says yes" in asked["why"], asked
    # Made with nobody's yes (a suggestion, as a nightly run makes them), it's never saved at all.
    for on in (False, True):
        res = (await call(hass, "routine", {"op": "suggest", "on": on, "config": config}, user_id=SPEAKER)).data
        assert res["saved"] is False and "lock" in res["why"], res
    assert Path(hass.config.path("automations.yaml")).read_text(encoding="utf-8") == "[]\n"
    assert (await call(hass, "routine", {"op": "save", "config": config, "confirmed": True}, user_id=alex)).data["saved"]


async def test_what_a_step_sends_is_not_a_step(hass: HomeAssistant, house) -> None:
    """A notification's button has an `action` of its own, and a template there hides nothing about what's switched."""
    button = {"action": "notify.notify", "data": {"message": "The lights came on", "data": {"actions": [{"action": "{{ 'DIM' }}", "title": "Dim them"}]}}}
    made = (await call(hass, "routine", {"op": "suggest", "config": _routine(_on(LAMP, ISLAND), button)}, user_id=SPEAKER)).data
    assert made["saved"] and made["guarded"] == [], made


async def test_a_house_rule_holds_through_a_script_however_the_script_names_things(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    warmer = async_mock_service(hass, "climate", "set_temperature")
    warm = {"action": "climate.set_temperature", "data": {"temperature": 25}}
    assert await async_setup_component(hass, "script", {"script": {
        "warm_all": {"sequence": [{**warm, "target": {"entity_id": "all"}}]},
        "warm": {"sequence": [{**warm, "target": {"entity_id": HEAT}}]},
        "cosy": {"sequence": [{"action": "script.warm"}]}}})
    for name in ("warm_all", "cosy"):
        async_expose_entity(hass, "conversation", f"script.{name}", True)
    await _said(hass, alex, "Only I change the heating", things=[HEAT])
    for eid in ("script.warm_all", "script.cosy"):
        assert await _act(hass, robin, "script.turn_on", eid) == {eid: "ADMIN ONLY"}
    assert warmer == []


async def test_a_suggestion_for_a_room_is_held_to_what_is_exposed_in_it(hass: HomeAssistant, house) -> None:
    den = ar.async_get(hass).async_get_area_by_name("Den").id
    config = _routine({"action": "light.turn_on", "target": {"area_id": den}})
    made = (await call(hass, "routine", {"op": "suggest", "config": config}, user_id=SPEAKER)).data
    assert made["saved"] and LAMP in made["things"], made
    async_expose_entity(hass, "conversation", LAMP, False)
    res = (await call(hass, "routine", {"op": "suggest", "config": config}, user_id=SPEAKER)).data
    assert res["saved"] is False and res["not_exposed"] == [LAMP], res


async def test_a_member_can_use_the_sun_the_clock_and_a_choice(hass: HomeAssistant, house) -> None:
    _, robin = await _people(hass)
    config = _routine({"if": [{"condition": "time", "after": "18:00:00"}], "then": [_on(LAMP), {"delay": "00:10:00"}], "else": [_on(ISLAND)]},
                      triggers=[{"trigger": "sun", "event": "sunset", "offset": "-00:20:00"}, {"trigger": "time", "at": "22:00:00"}],
                      conditions=[{"condition": "sun", "after": "sunset"}], mode="single")
    res = (await call(hass, "routine", {"op": "check", "config": config}, user_id=robin)).data
    assert res["ok"] and res["valid"], res


async def test_a_member_can_start_from_coming_home_but_not_from_anothers(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    hass.states.async_set("person.robin", "home", {"user_id": robin})
    hass.states.async_set("person.alex", "home", {"user_id": alex})
    for eid, ok in (("person.robin", True), ("person.alex", False)):
        config = _routine(_on(LAMP), triggers=[{"trigger": "state", "entity_id": eid, "to": "home"}])
        assert (await call(hass, "routine", {"op": "save", "config": config}, user_id=robin)).data["ok"] is ok, eid


async def test_the_heating_or_a_sound_in_a_members_routine_still_needs_their_yes(hass: HomeAssistant, house) -> None:
    _, robin = await _people(hass)
    config = _routine(_on(HEAT, action="climate.set_temperature", temperature=20))
    asked = (await call(hass, "routine", {"op": "save", "config": config}, user_id=robin)).data
    assert asked["saved"] is False and "says yes" in asked["why"]
    assert (await call(hass, "routine", {"op": "save", "config": config, "confirmed": True}, user_id=robin)).data["ok"]


async def test_house_rules_hold_a_members_routines(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    before = (await call(hass, "routine", {"op": "save", "config": _routine(_on(LAMP), alias="Den at dusk")}, user_id=robin)).data["id"]
    added = await _said(hass, alex, "After nine the den lamp is mine", things=[LAMP], between="21:00-07:00")
    assert added["routines"] == ["Den at dusk"] and "keep running" in added["say"]  # said, not silently stopped
    for args in ({"op": "save", "config": _routine(_on(LAMP))}, {"op": "try", "id": before}):  # a routine may run at any hour
        res = (await call(hass, "routine", args, user_id=robin)).data
        assert res["ok"] is False and "After nine the den lamp is mine" in res["why"], res
    assert (await call(hass, "routine", {"op": "save", "config": _routine(_on(ISLAND))}, user_id=robin)).data["ok"]
    # Nobody signed in can't suggest one either.
    res = (await call(hass, "routine", {"op": "suggest", "on": True, "config": _routine(_on(LAMP, ISLAND))}, user_id=SPEAKER)).data
    assert res["saved"] is False and "den lamp is mine" in res["why"]
    # And "only I make routines here" stops it altogether, without touching the one that's there.
    await _said(hass, alex, "Only I make routines here", routines=True)
    res = (await call(hass, "routine", {"op": "save", "config": _routine(_on(ISLAND))}, user_id=robin)).data
    assert res["ok"] is False and "Only I make routines here" in res["why"]
    assert (await call(hass, "routine", {"op": "save", "config": _routine(_on(ISLAND))}, user_id=alex)).data["ok"]
    assert (await call(hass, "routine", {"op": "delete", "id": before}, user_id=robin)).data["ok"]


async def test_what_was_switched_before_a_rule_is_not_put_back_past_it(hass: HomeAssistant, house) -> None:
    alex, robin = await _people(hass)
    done = _switches(hass)
    hass.states.async_set(LAMP, "off", {})
    res = await call(hass, "act", {"action": "light.turn_on", "entity_ids": [LAMP]}, user_id=robin)
    await _said(hass, alex, "The den lamp is mine", things=[LAMP])
    before = len(done)
    out = await call(hass, "undo", {"change_id": res.data["change_id"]}, user_id=robin)
    assert out.error and len(done) == before
