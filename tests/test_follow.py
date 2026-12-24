"""Lights that follow people, in a test Home Assistant: which sensors and lights it uses, what it does with them, a
person's hand, daylight, who may turn it on, and that it stays small."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sunrise import cloud
from custom_components.sunrise import movement as M
from custom_components.sunrise.const import CONF_FOLLOW, CONF_READ_UNEXPOSED

from .conftest import SPEAKER, call, owner, setup_integration

ROOMS = ("den", "hall")
ON = {CONF_FOLLOW: True}


@pytest.fixture
def clock(monkeypatch):
    """The time the lights go by, moved by hand."""
    class Clock:
        now = time.time()

    monkeypatch.setattr("custom_components.sunrise.follow.time.time", lambda: Clock.now)
    return Clock


class Home:
    """Two rooms, each with a dimmable lamp, a plain one, a motion sensor and its movement score."""

    def __init__(self, hass: HomeAssistant, clock) -> None:
        self.hass, self.clock, self.calls = hass, clock, []

    async def build(self, options: dict | None = None, exposed: bool = True) -> Home:
        from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
        from homeassistant.setup import async_setup_component

        hass = self.hass
        assert await async_setup_component(hass, "homeassistant", {})
        areas, devs, ents = ar.async_get(hass), dr.async_get(hass), er.async_get(hass)
        maker = MockConfigEntry(domain="esphome", title="sensors")
        maker.add_to_hass(hass)
        for room in ROOMS:
            dev = devs.async_get_or_create(config_entry_id=maker.entry_id, identifiers={("esphome", room)}, name=room)
            devs.async_update_device(dev.id, area_id=areas.async_create(room).id)
            for domain, what in (("light", "lamp"), ("light", "plain"), ("binary_sensor", "motion"), ("sensor", "movement_score")):
                e = ents.async_get_or_create(domain, "esphome", f"{room}_{what}", suggested_object_id=f"{room}_{what}", device_id=dev.id,
                                             config_entry=maker)
                async_expose_entity(hass, "conversation", e.entity_id, exposed)
            hass.states.async_set(f"light.{room}_lamp", "off", {"supported_color_modes": ["brightness"]})
            hass.states.async_set(f"light.{room}_plain", "off", {"supported_color_modes": ["onoff"]})
            hass.states.async_set(f"binary_sensor.{room}_motion", "off", {"device_class": "motion"})
            hass.states.async_set(f"sensor.{room}_movement_score", "0.0")
        hass.states.async_set("person.robin", "home")
        hass.states.async_set("sun.sun", "below_horizon")

        async def turn(call_: ServiceCall) -> None:
            eid, on = call_.data["entity_id"], call_.service == "turn_on"
            self.calls.append((eid, call_.service, call_.data.get("brightness")))
            attrs = {k: v for k, v in hass.states.get(eid).attributes.items() if k != "brightness"}
            if on and "brightness" in attrs["supported_color_modes"]:
                attrs["brightness"] = call_.data.get("brightness", 255)
            hass.states.async_set(eid, "on" if on else "off", attrs, context=call_.context)

        hass.services.async_register("light", "turn_on", turn)
        hass.services.async_register("light", "turn_off", turn)
        self.entry = await setup_integration(hass, options=ON if options is None else options)
        self.follow = self.entry.runtime_data.follow
        self.uid = await owner(hass)
        return self

    async def hand(self, light: str, on: bool = True, **data) -> None:
        await self.hass.services.async_call("light", "turn_on" if on else "turn_off", {"entity_id": f"light.{light}", **data},
                                            blocking=True, context=Context(user_id=self.uid))
        await self.hass.async_block_till_done()

    async def go(self, seconds: float, moving: str | None = None) -> None:
        for room in ROOMS:
            self.hass.states.async_set(f"sensor.{room}_movement_score", "0.9" if room == moving else "0.0")
            self.hass.states.async_set(f"binary_sensor.{room}_motion", "on" if room == moving else "off", {"device_class": "motion"})
        for _ in range(int(seconds)):
            self.clock.now += 1
            self.follow._second(None)
            await self.hass.async_block_till_done()

    async def lived_in(self) -> None:
        """Someone has had both rooms lit their way, and gone to bed."""
        for room in ROOMS:
            await self.hand(f"{room}_lamp", brightness=180)
        await self.go(70)
        for room in ROOMS:
            await self.hand(f"{room}_lamp", False)
        self.follow.dark.clear()
        for r in self.follow.model.rooms.values():
            r.here = False
        self.calls.clear()

    def is_on(self, light: str) -> bool:
        return self.hass.states.get(f"light.{light}").state == "on"


async def test_on_as_people_had_it_off_once_they_are_in_the_next_room(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(4, "den")
    assert home.calls == [("light.den_lamp", "turn_on", 180)]  # the lamp they use, as bright as they had it; not the plain one
    await home.go(600)
    assert home.is_on("den_lamp")  # still there, sitting still
    await home.go(3, "den")
    await home.go(4, "hall")
    assert home.is_on("hall_lamp")
    home.calls.clear()
    await home.go(M.EMPTY_S + M.DIM_S + 5)
    assert home.calls == [("light.den_lamp", "turn_on", 60), ("light.den_lamp", "turn_off", None)]


async def test_moving_while_it_dims_puts_it_back_as_it_was(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(4, "den")
    await home.go(4, "hall")
    await home.go(M.EMPTY_S + 3)
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 60
    await home.go(2, "den")
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 180


async def test_a_room_nobody_ever_lit_stays_as_it_is(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.go(5, "den")
    assert home.calls == []


async def test_a_glow_ahead_on_lamps_that_dim_and_out_again(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    room = next(k for k, a in home.follow.areas.items() if a.name == "den")
    await home.follow._do(M.Do("ahead", room, .9))
    assert home.calls == [("light.den_lamp", "turn_on", 51)]
    await home.follow._do(M.Do("fade", room))
    assert not home.is_on("den_lamp")
    await home.follow._do(M.Do("ahead", room, .9))
    await home.go(3, "den")
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 180


async def test_by_day_it_turns_nothing_on_unless_the_room_says_it_is_dark(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    hass.states.async_set("sun.sun", "above_horizon")
    await home.go(4, "den")
    assert home.calls == []
    dev = er.async_get(hass).async_get("light.hall_lamp").device_id
    er.async_get(hass).async_get_or_create("sensor", "esphome", "hall_lux", suggested_object_id="hall_lux", device_id=dev)
    hass.states.async_set("sensor.hall_lux", "4", {"device_class": "illuminance"})
    home.follow._find()
    await home.go(4, "hall")
    assert home.is_on("hall_lamp")


async def test_switched_off_with_someone_there_it_stays_dark_until_they_want_it(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(4, "den")
    await home.go(300)
    await home.hand("den_lamp", False)  # to bed
    home.calls.clear()
    for _ in range(3):  # turning over, up to the hall and back
        await home.go(200)
        await home.go(4, "den")
        await home.go(4, "hall")
        await home.go(60)
    await home.go(4, "den")
    assert not [c for c in home.calls if c[0] == "light.den_lamp"]
    await home.hand("den_lamp", True)
    assert not home.follow.dark


async def test_switched_off_on_the_way_out_it_is_lit_the_next_time(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(30, "den")
    await home.hand("den_lamp", False)
    await home.go(3, "den")
    await home.go(5, "hall")
    await home.go(120)
    await home.go(4, "den")
    assert home.is_on("den_lamp")


async def test_only_exposed_lights_and_never_one_a_rule_keeps(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    res = await call(hass, "house_rules", {"op": "add", "words": "only I touch the den lamp", "things": ["light.den_lamp"]})
    assert not res.error, res.data
    home.follow._find()
    assert "light.den_lamp" not in home.follow._light and "light.den_plain" in home.follow._light


async def test_nothing_it_isnt_shown(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build(exposed=False)
    assert home.follow._light == {}


async def test_what_it_switches_is_nobodys_habit_and_holds_off_no_routine(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    rt = home.entry.runtime_data
    held, pairs = dict(rt.hand.held), str(rt.heard.data["pairs"])
    await home.go(4, "den")
    assert home.is_on("den_lamp") and rt.hand.held == held and str(rt.heard.data["pairs"]) == pairs


async def test_off_until_an_administrator_asks_and_undoable(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build(options={CONF_READ_UNEXPOSED: False})
    await home.go(5, "den")
    assert not home.follow.on and not home.follow._stop and home.follow.model.names == []
    member = await hass.auth.async_create_user("Robin", group_ids=["system-users"])
    for who in (member.id, SPEAKER):
        assert (await call(hass, "routine", {"op": "follow", "on": True}, user_id=who)).error or not home.follow.on
        assert not home.follow.on
    told = (await call(hass, "routine", {"op": "follow"})).data
    assert told["on"] is False and {r["room"] for r in told["rooms"]} == set(ROOMS) and home.follow._watching is None
    done = (await call(hass, "routine", {"op": "follow", "on": True})).data
    assert done["ok"] and home.follow.on and home.follow._stop
    assert home.entry.options == {CONF_READ_UNEXPOSED: False, CONF_FOLLOW: True, "lights_follow_rooms": []}
    assert (await call(hass, "undo", {"change_id": done["change_id"]})).data["ok"]
    await hass.async_block_till_done()
    assert not home.follow.on and not home.follow._stop


async def test_turned_off_halfway_nothing_is_left_dimmed(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(4, "den")
    await home.go(4, "hall")
    await home.go(M.EMPTY_S + 3)
    await call(hass, "routine", {"op": "follow", "on": False})
    await hass.async_block_till_done()
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 180


async def test_it_remembers_over_a_restart_and_what_falls_out_is_never_handed_to_the_cloud(hass: HomeAssistant, clock, monkeypatch) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    for _ in range(3):
        for room in ROOMS:
            await home.go(60)  # long enough for the room they left to go dark
            await home.go(4, "hall" if room == "den" else "den")
            await home.go(4, room)
    trips, looks = list(home.follow.model.trips), home.follow.looks
    assert len(trips) >= 5
    assert await hass.config_entries.async_reload(home.entry.entry_id)
    await hass.async_block_till_done()
    again = home.entry.runtime_data.follow
    assert again is not home.follow and list(again.model.trips) == trips and again.looks == looks
    offered = []
    monkeypatch.setattr(cloud, "forward", lambda *a: offered.append(a))
    for i in range(M.TRIPS):
        again.model.trips.add(i, M.NOWHERE, 0, 1, 5, 0)
    assert offered == [] and len(again.model.trips) == M.TRIPS and trips[0] not in list(again.model.trips)
    path = Path(home.entry.runtime_data.store.root) / "movement.ring"
    await again.save()
    assert path.stat().st_size == again.model.trips.size


async def test_kept_to_one_room_only_its_lights_are_switched_and_the_next_room_still_shows_leaving(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build(options={})
    refused = await call(hass, "routine", {"op": "follow", "on": True, "rooms": ["the attic"]})
    assert refused.error and not home.follow.on  # never quietly the whole house
    done = (await call(hass, "routine", {"op": "follow", "on": True, "rooms": [" DEN "]})).data
    assert done["ok"] and done["only_these_rooms"] == ["den"] and [r["room"] for r in done["rooms"]] == ["den"] and done["sees_people_leave"]
    await home.lived_in()
    await home.go(4, "den")
    await home.go(4, "hall")
    await home.go(M.EMPTY_S + M.DIM_S + 5)
    assert [c[:2] for c in home.calls] == [("light.den_lamp", "turn_on"), ("light.den_lamp", "turn_on"), ("light.den_lamp", "turn_off")]
    await home.go(300, "hall")
    assert not [c for c in home.calls if "hall" in c[0]]


async def test_changing_the_rooms_puts_a_dimmed_one_back_and_undo_brings_the_choice_back(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build()
    await home.lived_in()
    await home.go(4, "den")
    await home.go(4, "hall")
    await home.go(M.EMPTY_S + 3)
    assert hass.states.get("light.den_lamp").attributes["brightness"] == 60
    changed = (await call(hass, "routine", {"op": "follow", "rooms": ["hall"]})).data
    assert home.follow.on and hass.states.get("light.den_lamp").attributes["brightness"] == 180
    assert changed["only_these_rooms"] == ["hall"]
    await call(hass, "undo", {"change_id": changed["change_id"]})
    await hass.async_block_till_done()
    assert home.follow.on and home.follow.told()["only_these_rooms"] is None and len(home.follow.told()["rooms"]) == 2


async def test_a_chosen_room_that_is_gone_does_not_become_every_room(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build(options={**ON, "lights_follow_rooms": ["not_here_any_more"]})
    assert home.follow.on and home.follow._light == {}


async def test_the_options_page_saves_the_rooms(hass: HomeAssistant, clock) -> None:
    home = await Home(hass, clock).build(options={})
    den = next(a.id for a in ar.async_get(hass).async_list_areas() if a.name == "den")
    page = await hass.config_entries.options.async_init(home.entry.entry_id)
    await hass.config_entries.options.async_configure(page["flow_id"], {CONF_READ_UNEXPOSED: True, CONF_FOLLOW: True, "lights_follow_rooms": [den]})
    await hass.async_block_till_done()
    assert home.follow.on and set(home.follow._light.values()) == {den}
