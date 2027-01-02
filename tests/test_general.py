"""The general tools: what an agent is given, that each call is held to the rules of what's under it, and that one device
or app can be read in full. The devices here are Home Assistant's own demo ones: nobody's make, every kind."""

from __future__ import annotations

import json
from typing import Any

import pytest

from homeassistant.components.mcp_server.server import _format_tool
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

from custom_components.sunrise import general as G
from custom_components.sunrise.api import SPECS
from custom_components.sunrise.const import DOMAIN, LLM_API_ID

from .conftest import SPEAKER, call, load_house, owner, setup_integration

HAVE = {s.name for s in SPECS}


async def instance(hass: HomeAssistant, platform: str = "mcp_server") -> llm.APIInstance:
    return await llm.async_get_api(hass, LLM_API_ID, llm.LLMContext(platform=platform, context=Context(), language="en", assistant="conversation", device_id=None))


async def share(hass: HomeAssistant, *ids: str, on: bool = True) -> None:
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    for eid in ids:
        async_expose_entity(hass, "conversation", eid, on)


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Home Assistant's demo things keep a clock of their own running."""
    return True


@pytest.fixture
async def demo(hass: HomeAssistant):
    """A house with one of every kind of thing, really answering."""
    await setup_integration(hass)
    assert await async_setup_component(hass, "demo", {"demo": {}})
    await hass.async_block_till_done()
    return hass


# --- what an agent is given ----------------------------------------------------------------------


async def test_an_agent_is_given_five_tools_that_never_change(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    api = await instance(hass)
    ours = [t for t in api.tools if t.integration == DOMAIN]
    assert [t.name for t in ours] == ["look", "act", "change", "guide", "notes"]
    listed = [_format_tool(t, api.custom_serializer) for t in ours]
    size = sum(len(json.dumps(t.model_dump(mode="json", exclude_none=True))) for t in listed)
    assert size < 7000, size  # every agent reads all of it on every step; it was 24,700
    by = {t.name: t.annotations for t in ours}
    assert by["look"].read_only and by["guide"].read_only and not by["look"].destructive
    assert by["change"].destructive and by["act"].destructive and by["act"].open_world and not by["change"].open_world


def test_every_ability_can_be_reached_through_a_general_tool() -> None:
    """Nothing the specs do was lost: each has a way to it, and each way leads to a real one."""
    reached = {op.tool for op in G.OPS}
    assert reached <= HAVE
    general = G.General()
    for args in ({}, {"name": "fix"}):
        reached.add(general.resolve("guide", args, HAVE).tool)
    for args in ({"op": "read"}, {"op": "read", "name": "house.md"}, {"op": "write", "name": "a.md", "text": "x"}, {"op": "delete", "name": "a.md"},
                 {"op": "history"}, {"op": "revert", "commit": "abcd"}):
        reached.add(general.resolve("notes", args, HAVE).tool)
    assert HAVE - reached == {"act"}  # act is itself


async def test_console_is_given_what_is_underneath(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    names = {t.name for t in (await instance(hass, "console")).tools if t.integration == DOMAIN}
    assert names == HAVE


async def test_a_tool_learned_by_its_old_name_still_answers(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    res = await call(hass, "house_map")
    assert not res.error and "rooms" in res.data
    with pytest.raises(Exception, match="not found"):
        await call(hass, "no_such_tool")


# --- a change says what it takes, and is held to the same rules ------------------------------------


async def test_a_change_with_only_its_name_says_what_it_takes_and_does_nothing(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    areas = len(ar.async_get(hass).areas)
    for do in G.General().names(G.CHANGE, HAVE):
        op = next(o for o in G.OPS if o.general == G.CHANGE and o.name == do)
        if not op.needs:
            continue
        told = (await call(hass, "change", {"do": do})).data
        assert told["do"] == do and told["changed"] is False and told["needs"] and told["what"], do
    assert len(ar.async_get(hass).areas) == areas
    wrong = (await call(hass, "change", {"do": "make.coffee"})).data
    assert "routine.save" in wrong["do"] and "no change called" in wrong["error"]
    half = (await call(hass, "change", {"do": "thing.rename", "target": "light.x"})).data
    assert half["missing"] == ["value"]


async def test_a_change_is_made_read_back_and_undone(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    made = (await call(hass, "change", {"do": "room.create", "target": "Library"})).data
    assert ar.async_get(hass).async_get_area_by_name("Library")
    gone = (await call(hass, "change", {"do": "undo", "target": made["change_id"]})).data
    assert gone["ok"] and ar.async_get(hass).async_get_area_by_name("Library") is None


async def test_who_may_change_what_is_the_same_through_the_general_tools(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await owner(hass)  # the first account made in a house is its owner
    member = (await hass.auth.async_create_user("Max", group_ids=["system-users"])).id
    for who in (member, SPEAKER):
        res = await call(hass, "change", {"do": "room.create", "target": "Library"}, user_id=who)
        assert res.error and "administrator" in res.data["error"]
        res = await call(hass, "change", {"do": "guide.save", "target": "x", "details": {"text": "t", "reason": "r"}}, user_id=member)
        assert res.error
    assert ar.async_get(hass).async_get_area_by_name("Library") is None
    res = await call(hass, "look", {"about": "audit"}, user_id=member)
    assert res.error and "administrator" in res.data["error"]


async def test_a_lock_needs_a_yes_and_a_private_lamp_stays_so(demo: HomeAssistant) -> None:
    hass = demo
    await share(hass, "lock.front_door", "light.ceiling_lights")
    await share(hass, "light.bed_light", on=False)
    res = (await call(hass, "act", {"action": "lock.unlock", "entity_ids": ["lock.front_door"]})).data
    assert res["results"][0]["result"] == "REFUSED"
    res = (await call(hass, "act", {"action": "light.turn_off", "entity_ids": ["light.bed_light"]})).data
    assert res["results"][0]["result"] == "NOT EXPOSED"


async def test_act_puts_the_last_thing_back(demo: HomeAssistant) -> None:
    hass = demo
    await share(hass, "light.ceiling_lights")
    before = hass.states.get("light.ceiling_lights").state
    service = "turn_off" if before == "on" else "turn_on"
    assert (await call(hass, "act", {"action": f"light.{service}", "entity_ids": ["light.ceiling_lights"]})).data["results"][0]["result"] == "CHECKED"
    assert (await call(hass, "act", {"action": "undo"})).data["ok"]
    assert hass.states.get("light.ceiling_lights").state == before


async def test_notes_and_guides_by_their_short_names(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    assert "text" in (await call(hass, "guide", {"name": "fix"})).data
    assert len((await call(hass, "guide")).data["skills"]) == 7
    assert (await call(hass, "notes", {"op": "write", "name": "house.md", "text": "# House\n", "reason": "first"})).data["commit"]
    assert (await call(hass, "notes", {"op": "read", "name": "house.md"})).data["text"].startswith("# House")
    assert (await call(hass, "notes", {"op": "history", "name": "house.md"})).data["commits"]


# --- one device, one app, in full ------------------------------------------------------------------


async def test_a_tv_says_its_inputs_and_what_it_can_do(demo: HomeAssistant) -> None:
    """Home Assistant's demo player: what it accepts comes from it, and only what it supports is there."""
    hass = demo
    await share(hass, "media_player.lounge_room")
    got = (await call(hass, "look", {"about": "device", "name": "lounge room"})).data
    thing = next(t for d in got.get("devices", []) for t in d["things"] if t["id"] == "media_player.lounge_room") if got.get("devices") else got["things"][0]
    st = hass.states.get("media_player.lounge_room")
    assert thing["state"] == st.state and "shared" not in thing
    assert got["actions"]["media_player.select_source"]["source"] == st.attributes["source_list"]
    assert "media_player.select_source" in thing["can"]
    from homeassistant.components.media_player import MediaPlayerEntityFeature as F

    assert ("media_player.shuffle_set" in thing["can"]) == bool(st.attributes["supported_features"] & F.SHUFFLE_SET)
    res = (await call(hass, "act", {"action": "media_player.select_source", "entity_ids": ["media_player.lounge_room"],
                                    "data": {"source": st.attributes["source_list"][-1]}})).data  # what it said is what act takes
    assert res["results"][0]["result"] == "CHECKED"


async def test_every_kind_of_thing_says_what_it_accepts(demo: HomeAssistant) -> None:
    hass = demo

    async def one(eid: str) -> tuple[dict[str, Any], dict[str, Any]]:
        got = (await call(hass, "look", {"about": "device", "name": eid})).data
        things = got.get("things", []) + [t for d in got.get("devices", []) for t in d.get("things", [])]
        thing = next(t for t in things if t["id"] == eid)
        return thing, {a: got["actions"][a] | thing.get("its_own", {}).get(a, {}) for a in thing.get("can", [])}

    _, can = await one("climate.hvac")
    assert can["climate.set_hvac_mode"]["hvac_mode?"] == hass.states.get("climate.hvac").attributes["hvac_modes"]
    assert can["climate.set_fan_mode"]["fan_mode"] == hass.states.get("climate.hvac").attributes["fan_modes"]
    assert " to " in str(can["climate.set_temperature"]["temperature?"])
    for domain in ("select", "number", "button", "fan", "cover", "light"):
        for st in hass.states.async_all(domain)[:1]:
            thing, can = await one(st.entity_id)
            assert thing["can"], domain
            if domain == "select":
                assert can["select.select_option"]["option"] == st.attributes["options"]
            if domain == "number":
                assert can["number.set_value"]["value"].startswith(f"{st.attributes['min']} to {st.attributes['max']}")
    lock, _ = await one("lock.front_door")
    assert lock["needs_yes"] is True
    sensor, can = await one(hass.states.async_all("sensor")[0].entity_id)
    assert not can and sensor["state"]


async def test_choosing_a_setting_is_checked_against_the_thing_itself(demo: HomeAssistant) -> None:
    hass = demo
    st = hass.states.async_all("select")[0]
    other = next(o for o in st.attributes["options"] if o != st.state)
    shut = (await call(hass, "act", {"action": "select.select_option", "entity_ids": [st.entity_id], "data": {"option": other}})).data
    assert shut["results"][0]["result"] == "NOT EXPOSED"  # dropdowns aren't shared unless someone does
    await share(hass, st.entity_id)
    row = (await call(hass, "act", {"action": "select.select_option", "entity_ids": [st.entity_id], "data": {"option": other}})).data["results"][0]
    assert row["result"] == "CHECKED" and row["now"] == other


async def test_a_device_is_told_with_its_settings_what_is_off_and_what_is_not_shared(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await load_house(hass)
    got = (await call(hass, "look", {"about": "device", "name": "den lamp"})).data
    assert got["found"] == 1
    lamp = got["devices"][0]
    assert lamp["room"] == "Den" and lamp["maker"] == "WiZ" and lamp["app"] == ["Den Lamp"]
    assert {t.get("part") for t in lamp["things"]} == {None, "diagnostic"}  # its signal strength too
    signal = next(t for t in lamp["things"] if t.get("part"))
    er.async_get(hass).async_update_entity(signal["id"], disabled_by=er.RegistryEntryDisabler.USER)
    got = (await call(hass, "look", {"about": "device", "name": "Den Lamp"})).data["devices"][0]
    assert got["switched_off_parts"] == ["Den Lamp Signal strength"]


async def test_a_device_out_of_reach_is_one_line(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await load_house(hass)
    got = (await call(hass, "look", {"about": "device", "name": "loft lamp"})).data["devices"][0]
    assert got["cant_reach"] is True and got["things"] == 2
    got = (await call(hass, "look", {"about": "device", "name": "loft lamp", "details": {"everything": True}})).data["devices"][0]
    assert {t["state"] for t in got["things"]} == {"can't reach"}


async def test_people_find_a_device_by_what_they_call_it(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await load_house(hass)
    for said, real in (("the TV in the den", "Den TV"), ("thermostat", "Thermostat"), ("sonos speaker", "Loft speaker"), ("media_player.den_tv", "Den TV"), ("robot", "Vacuum")):
        got = (await call(hass, "look", {"about": "device", "name": said})).data
        assert [d["device"] for d in got["devices"]] == [real], (said, got)
    several = (await call(hass, "look", {"about": "device", "name": "kitchen"})).data
    assert several["found"] >= 4
    nothing = (await call(hass, "look", {"about": "device", "name": "den tvv"})).data
    assert nothing["found"] == 0 and "Den TV" in nothing["nearest"]


async def test_an_app_is_told_with_everything_it_brought(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await load_house(hass)
    apps = {a["integration"]: a for a in (await call(hass, "look", {"about": "app"})).data["apps"]}
    assert apps["wiz"]["devices"] == 11 and apps["wiz"]["wrong"]
    assert "sunrise" not in apps
    got = (await call(hass, "look", {"about": "app", "name": "sonos"})).data
    assert got["apps"][0]["devices"] == 1 and got["devices"][0]["device"] == "Loft speaker"
    many = (await call(hass, "look", {"about": "app", "name": "wiz"})).data
    assert many["found"] == 11 and "things" in many["devices"][0] and "actions" not in many
    only = (await call(hass, "look", {"about": "app", "name": "wiz", "details": {"device": "den lamp"}})).data
    assert [d["device"] for d in only["devices"]] == ["Den Lamp"]
    assert (await call(hass, "look", {"about": "app", "name": "netflix"})).data["found"] == 0


async def test_a_member_is_told_only_what_is_shared(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    await load_house(hass)
    await share(hass, "light.den_lamp")
    await share(hass, "media_player.den_tv", on=False)
    await owner(hass)  # the first account made in a house is its owner
    member = (await hass.auth.async_create_user("Max", group_ids=["system-users"])).id
    lamp = (await call(hass, "look", {"about": "device", "name": "den lamp"}, user_id=member)).data["devices"][0]
    assert [t["id"] for t in lamp["things"]] == ["light.den_lamp"]
    tv = (await call(hass, "look", {"about": "device", "name": "den tv"}, user_id=member)).data
    assert tv["found"] == 0 and "Den TV" not in tv["nearest"]


async def test_nothing_that_opens_a_picture_or_says_where_someone_is_gets_out(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    hass.states.async_set("camera.porch", "idle", {"friendly_name": "Porch cam", "access_token": "abc123", "entity_picture": "/api/camera_proxy/x?token=abc123"})
    hass.states.async_set("device_tracker.sam", "home", {"friendly_name": "Sam phone", "latitude": 1.5, "longitude": 2.5, "ip": "10.0.0.9", "battery_level": 70})
    for name in ("porch cam", "sam phone"):
        text = json.dumps((await call(hass, "look", {"about": "device", "name": name})).data)
        assert "abc123" not in text and "1.5" not in text and "10.0.0.9" not in text
    assert "70" in text


def test_advice_from_underneath_is_in_the_general_names() -> None:
    general = G.General()
    assert general.reworded({"error": "no routine 'x'; op=list lists them", "text": "op=list"}, "routine") == {
        "error": "no routine 'x'; look about=routines lists them", "text": "op=list"}
    fix = general.reworded({"fix": {"tool": "fix_device", "op": "update_host", "what": "point at it"}}, "diagnose_device")
    assert fix == {"fix": {"with": "change device.address", "what": "point at it"}}


def test_a_small_models_slips_are_forgiven() -> None:
    general = G.General()
    assert general.resolve("change", {"do": "routine_save", "details": '{"config": {"alias": "x"}}'}, HAVE) == G.Call("routine", {"op": "save", "config": {"alias": "x"}})
    assert general.resolve("look", {"about": "routine"}, HAVE) == G.Call("routine", {"op": "list"})
    assert general.resolve("change", {"do": "thing.move", "target": "light.a", "value": "Den"}, HAVE).args["value"] == "Den"
    assert general.resolve("change", {"do": "routine.delete", "target": "1", "op": "save"}, HAVE).args["op"] == "delete"  # never another op than it said


@pytest.mark.parametrize("args", [None, [], "x", {"about": None}, {"about": 3}])
def test_nonsense_gets_an_answer(args: Any) -> None:
    assert isinstance(G.General().resolve("look", args, HAVE), G.Tell)


# --- an update that no longer ships a guide --------------------------------------------------------


def test_a_guide_no_longer_shipped_goes_unless_the_person_made_it_theirs(tmp_path) -> None:
    from custom_components.sunrise.store import RUBRIC_REF, Store

    def text(name: str, more: str = "") -> str:
        return f"---\nname: {name}\ndescription: what it does and when\n---\n\n{RUBRIC_REF}\n{more}"

    shipped, store = tmp_path / "shipped", Store(tmp_path / "sunrise")
    for name in ("routines", "explain", "self-knowledge"):
        (shipped / name).mkdir(parents=True)
        (shipped / name / "SKILL.md").write_text(text(name))
    store.install_shipped(shipped, "1")
    store.write("explain", text("explain", "My own words.\n"), author="user", reason="mine")
    store.write("bedtime", text("bedtime"), author="user", reason="mine")
    for name in ("explain", "self-knowledge"):
        (shipped / name / "SKILL.md").unlink()
    done = store.install_shipped(shipped, "2")
    assert done["retired"] == ["self-knowledge"] and done["kept_user_copy"] == ["explain"]
    assert {s["name"]: s["origin"] for s in store.list()} == {"routines": "product", "explain": "user", "bedtime": "user"}
    assert "My own words." in store.read("explain")
    assert not any(store.install_shipped(shipped, "2").values())


async def test_a_part_of_a_guide_is_read_by_name_and_listed_only_when_the_person_changed_it(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    part = (await call(hass, "guide", {"name": "add-a-device"})).data["text"]
    assert "add-a-device" not in {s["name"] for s in (await call(hass, "guide")).data["skills"]}
    await call(hass, "change", {"do": "guide.save", "target": "add-a-device", "details": {"text": part + "\nOurs.\n", "reason": "ours"}})
    assert "add-a-device" in {s["name"] for s in (await call(hass, "guide")).data["skills"]}


async def test_a_player_that_reads_as_it_did_before_is_said_to(hass: HomeAssistant) -> None:
    """An idle TV counts as on, so "turn on the TV" was CHECKED with nothing to show for it (a real chat, December 2026)."""
    from pytest_homeassistant_custom_component.common import async_mock_service

    await setup_integration(hass)
    hass.states.async_set("media_player.den_tv", "idle", {"friendly_name": "Den TV"})
    await share(hass, "media_player.den_tv")
    async_mock_service(hass, "media_player", "turn_on")
    row = (await call(hass, "act", {"action": "media_player.turn_on", "entity_ids": ["media_player.den_tv"]})).data["results"][0]
    assert row["result"] == "CHECKED" and "doesn't show" in row["same"]
