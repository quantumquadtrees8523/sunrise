"""Lights that follow people: on ahead of someone, off once they've gone into another room. `movement.py` works out
who is where and where they're heading; this reads the sensors, switches the lights, and keeps what was learned.

Off until an administrator turns it on (Sunrise's options, or by asking: `routine` op=follow). It works with any
motion or presence sensor that has a room. A Wi-Fi motion sensor that also gives a movement score does better.

It can be kept to some rooms (`rooms`): only their lights are ever switched, and only trips that say something about
them are kept. The other rooms' sensors are still read, since going into another room is how leaving shows.

What it will and won't do:
- Only lights exposed to voice assistants, never one a house rule keeps for administrators.
- It turns on what people had on there last: the same lights, as bright. Until it has seen that, it leaves a room dark.
- Ahead of someone is a glow, on lights that dim. The room is lit once somebody is in it.
- It turns lights on only when it's dark: the sun is down, or the room's own light sensor says so.
- A person's hand wins: a room switched off with someone in it stays dark until someone switches it on, or morning.
- Before a light goes off it dims, and any movement brings it back. A sensor that stops answering turns nothing off.

Where people walk never leaves this machine. The newest trips are kept in one file that never grows (`ring.py`); the
ones that fall out are gone, and are never handed to `cloud.py` (owner, 2026-12-24: "keep trips on the box")."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import Context, Event, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .access import DEFAULT_ASSISTANT, GUESTS, exposed
from .const import CONF_FOLLOW, CONF_FOLLOW_ROOMS, FOLLOW_DEFAULT
from .hand import LIGHT_KEPT, Hand, _trim
from .movement import AHEAD_S, TRIPS, Do, Movement
from .rules import Rules, room_of
from .store import Store

FEELS = ("motion", "occupancy", "presence")
SCORE = "movement_score"
UNKNOWN = ("unavailable", "unknown")
GLOW, DIMMED = 51, 77  # of 255: a fifth ahead of someone, a third when asking whether anyone is still there
DARK_LX = 30.0
LEAVING_S = 60.0  # switched off this shortly before leaving: that was leaving, not wanting it dark
SETTLED_S = 60.0  # what's on this long after someone touched it is how they want the room
ECHO_S = 10.0  # a light may report an old state this long after being switched
LOOK_AGAIN = timedelta(minutes=5)  # new sensors, lights and rooms


@dataclass
class Area:
    name: str
    motion: list[str] = field(default_factory=list)
    scores: list[str] = field(default_factory=list)
    lux: list[str] = field(default_factory=list)
    lights: list[str] = field(default_factory=list)


def _kept(st: State) -> dict[str, Any]:
    """What a light is put back with (one way of saying the color, not two)."""
    attrs = {k: st.attributes[k] for k in LIGHT_KEPT if st.attributes.get(k) is not None}
    if attrs.get("color_temp_kelvin"):
        attrs.pop("hs_color", None)
    return attrs


def _dims(st: State) -> bool:
    return any(str(m) != "onoff" for m in st.attributes.get("supported_color_modes") or ())


class Follow:
    def __init__(self, hass: HomeAssistant, store: Store, hand: Hand, rules: Rules, options: Callable[[], dict[str, Any]]) -> None:
        self.hass, self.store, self.hand, self.rules, self.options = hass, store, hand, rules, options
        self.model = Movement()
        self.areas: dict[str, Area] = {}
        self.looks: dict[str, dict[str, dict[str, Any]]] = {}  # room → the lights people had on there, and how
        self.dark: dict[str, float] = {}  # rooms someone switched off while in them, and when
        self._sensor: dict[str, str] = {}  # sensor → room
        self._light: dict[str, str] = {}
        self._before: dict[str, dict[str, dict[str, Any]]] = {}  # rooms dimmed now, and how they were
        self._glowing: dict[str, list[str]] = {}
        self._touched: dict[str, float] = {}
        self._did: dict[str, float] = {}  # light → when this last switched it
        self._locks: dict[str, asyncio.Lock] = {}
        self._stop: list[Callable[[], None]] = []
        self._watching: Callable[[], None] | None = None

    @property
    def on(self) -> bool:
        return bool(self.options().get(CONF_FOLLOW, FOLLOW_DEFAULT))

    def mine(self, room: str) -> bool:
        """Whether this room's lights are ever switched. A chosen room that's gone never turns into every room."""
        return not (only := self.options().get(CONF_FOLLOW_ROOMS)) or room in only

    # --- starting and stopping ------------------------------------------------------------------

    def load(self) -> None:
        self.model.trips.load(self.store.root / "movement.ring")
        kept = self.store.get("movement", {}) or {}
        self.model.restore(kept.get("model") or {})
        self.looks = kept.get("looks") or {}

    async def save(self) -> None:
        # The rooms first: the trips are written in their numbers.
        if self.model.names:
            await self.hass.async_add_executor_job(self.store.put, "movement", {"model": self.model.state(), "looks": self.looks})
        if (write := self.model.trips.saving(self.store.root / "movement.ring")) is not None:
            await self.hass.async_add_executor_job(write)

    async def set_up(self) -> None:
        """Start, stop or change rooms, whichever the options say now."""
        if self.on and self._stop:
            await self._put_back([r for r in {*self._glowing, *self._before} if not self.mine(r)])
            self._find()
        elif self.on:
            self._find()
            self._stop = [async_track_time_interval(self.hass, self._second, timedelta(seconds=1)),
                          async_track_time_interval(self.hass, self._find, LOOK_AGAIN)]
        elif self._stop:
            await self.stop()

    async def stop(self) -> None:
        """Nothing is left half done: what glowed goes off, what was dimmed is put back."""
        for stop in (*self._stop, *([self._watching] if self._watching else [])):
            stop()
        self._stop, self._watching = [], None
        await self._put_back([*self._glowing, *self._before])
        await self.save()

    async def _put_back(self, rooms: list[str]) -> None:
        for room in rooms:
            await self._do(Do("fade", room))
            await self._do(Do("back", room))

    # --- the house ------------------------------------------------------------------------------

    @callback
    def _find(self, _now: datetime | None = None) -> None:
        """Which sensors and lights each room has now."""
        ents = er.async_get(self.hass)
        areas = {a.id: Area(a.name) for a in ar.async_get(self.hass).async_list_areas()}
        for st in self.hass.states.async_all(("binary_sensor", "sensor", "light")):
            room = room_of(self.hass, st.entity_id)
            if room not in areas:
                continue
            area, kind = areas[room], st.attributes.get("device_class")
            if st.domain == "light":
                if self.mine(room) and exposed(self.hass, DEFAULT_ASSISTANT, st.entity_id) and not isinstance(st.attributes.get("entity_id"), list | tuple) \
                        and not self.rules.held(st.entity_id, any_hour=True):
                    area.lights.append(st.entity_id)
            elif st.domain == "sensor":
                reg = ents.async_get(st.entity_id)
                if st.entity_id.endswith(SCORE) or (reg and str(reg.unique_id).endswith(SCORE)):
                    area.scores.append(st.entity_id)
                elif kind == "illuminance":
                    area.lux.append(st.entity_id)
            elif kind in FEELS:
                area.motion.append(st.entity_id)
        self.areas = {k: a for k, a in areas.items() if a.motion}
        self._sensor = {e: k for k, a in self.areas.items() for e in (*a.motion, *a.scores)}
        self._light = {e: k for k, a in self.areas.items() for e in a.lights}
        self.model.only = set(only) if (only := self.options().get(CONF_FOLLOW_ROOMS)) else None
        for gone in set(self.model.names) - set(self.areas):
            self.model.feel(gone, None)
        for room in self.areas:
            self._feel(room)
        if self._watching:
            self._watching()
        self._watching = async_track_state_change_event(self.hass, [*self._sensor, *self._light], self._changed)

    @callback
    def _feel(self, room: str) -> None:
        area, states = self.areas[room], self.hass.states
        told = [st.state for e in area.motion if (st := states.get(e)) and st.state not in UNKNOWN]
        scores = []
        for e in area.scores:
            try:
                scores.append(float(states.get(e).state))
            except (AttributeError, ValueError):
                continue
        self.model.feel(room, "on" in told if told else None, max(scores) if scores else None)

    @callback
    def _changed(self, event: Event) -> None:
        new, old, now = event.data.get("new_state"), event.data.get("old_state"), time.time()
        entity_id = event.data["entity_id"]
        if room := self._sensor.get(entity_id):
            self._feel(room)
            self._tick(now)
        elif (room := self._light.get(entity_id)) and new and old:
            self._light_changed(room, new, old, now)

    @callback
    def _light_changed(self, room: str, new: State, old: State, now: float) -> None:
        if UNKNOWN[0] in (new.state, old.state) or UNKNOWN[1] in (new.state, old.state) or not self.hand.by_hand(new.context):
            return
        if not new.context.user_id and now - self._did.get(new.entity_id, 0) < ECHO_S:
            return  # the light catching up with what this just did
        if new.state == old.state and _kept(new) == _kept(old):
            return
        self._before.pop(room, None)
        self._glowing.pop(room, None)
        self._touched[room] = now
        if new.state == "on":
            self.dark.pop(room, None)
            self.model.hand(room, True, now)
        elif not self._lit(room):
            self.dark[room] = now

    # --- every second, and at every change --------------------------------------------------------

    @callback
    def _second(self, _now: datetime) -> None:
        now = time.time()
        self._tick(now)
        for room, since in list(self._touched.items()):
            if now - since >= SETTLED_S:
                del self._touched[room]
                if room in self.areas and (lit := self._lit(room)):
                    self.looks[room] = lit
        if self.dark:
            day, people = self._sun_up(), self.people()
            for room, since in list(self.dark.items()):
                if day:
                    del self.dark[room]
                elif people == 1 and 0 < self.model.left(room) - since < LEAVING_S:
                    del self.dark[room]  # they switched it off on the way out: next time they come in, it's lit
                    self.model.empty(room)

    @callback
    def _tick(self, now: float) -> None:
        for do in self.model.tick(now, dt_util.now().hour // 6, self.people()):
            self.hass.async_create_task(self._do(do))

    def people(self) -> int | None:
        """How many are home, when that can be known: everyone is tracked and nobody is staying over."""
        states = [st.state for st in self.hass.states.async_all("person")]
        if not states or self.hass.data.get(GUESTS) or any(s in UNKNOWN for s in states):
            return None
        return states.count("home")

    def _sun_up(self) -> bool:
        return (sun := self.hass.states.get("sun.sun")) is not None and sun.state == "above_horizon"

    def _is_dark(self, area: Area) -> bool:
        for e in area.lux:
            try:
                return float(self.hass.states.get(e).state) < DARK_LX
            except (AttributeError, ValueError):
                continue
        return not self._sun_up()

    def _lit(self, room: str) -> dict[str, dict[str, Any]]:
        states = [self.hass.states.get(e) for e in self.areas[room].lights]
        return {st.entity_id: _kept(st) for st in states if st and st.state == "on"}

    # --- the lights -------------------------------------------------------------------------------

    async def _do(self, do: Do) -> None:
        if do.room not in self.areas:
            return
        async with self._locks.setdefault(do.room, asyncio.Lock()):
            await {"ahead": self._ahead, "light": self._light_up, "fade": self._fade, "dim": self._dim, "back": self._back, "off": self._off}[do.what](do.room)

    async def _ahead(self, room: str) -> None:
        area = self.areas[room]
        if room in self.dark or self._lit(room) or not self._is_dark(area):
            return
        look = self.looks.get(room) or {}
        lights = [e for e in area.lights if e in look and (st := self.hass.states.get(e)) and _dims(st)]
        if lights:
            self._glowing[room] = lights
            for e in lights:
                await self._switch(e, True, {**look[e], "brightness": min(GLOW, look[e].get("brightness") or GLOW), "transition": 1})

    async def _light_up(self, room: str) -> None:
        """Somebody is in the room now."""
        area, glowing = self.areas[room], self._glowing.pop(room, [])
        if room in self.dark or (not glowing and (self._lit(room) or not self._is_dark(area))):
            return
        for e, how in (self.looks.get(room) or {}).items():
            if e in area.lights:
                await self._switch(e, True, {**how, "transition": 1})

    async def _fade(self, room: str) -> None:
        for e in self._glowing.pop(room, ()):
            await self._switch(e, False, {"transition": 2})

    async def _dim(self, room: str) -> None:
        self._glowing.pop(room, None)
        if not (lit := self._lit(room)):
            return
        self._before[room] = self.looks[room] = lit
        for e, was in lit.items():
            if _dims(self.hass.states.get(e)):
                await self._switch(e, True, {"brightness": max(1, min(DIMMED, (was.get("brightness") or 255) // 3)), "transition": 3})

    async def _back(self, room: str) -> None:
        for e, was in self._before.pop(room, {}).items():
            await self._switch(e, True, {**was, "transition": 1})

    async def _off(self, room: str) -> None:
        self._before.pop(room, None)
        for e in self._lit(room):
            await self._switch(e, False, {"transition": 2})

    async def _switch(self, entity_id: str, on: bool, data: dict[str, Any]) -> None:
        ctx = Context()
        self.hand.ours[ctx.id] = None  # not a person's hand, and nothing the house should learn from
        _trim(self.hand.ours)
        self._did[entity_id] = time.time()
        try:
            await self.hass.services.async_call("light", "turn_on" if on else "turn_off", {"entity_id": entity_id, **data}, blocking=True, context=ctx)
        except Exception:  # noqa: BLE001  (a light that can't be reached: the others still go on)
            pass

    # --- what to say about it -----------------------------------------------------------------------

    def told(self) -> dict[str, Any]:
        """For the agent: whether it's on, which rooms it can and can't look after, and how well it guesses."""
        if not self.on:
            self._find()
            if self._watching:
                self._watching()
                self._watching = None
        guesses, names = self.model.guesses, {a.id: a.name for a in ar.async_get(self.hass).async_list_areas()}
        ready = {k: a for k, a in self.areas.items() if a.lights}
        blind = sorted({names[r] for st in self.hass.states.async_all("light") if (r := room_of(self.hass, st.entity_id)) in names and r not in self.areas and self.mine(r)})
        only = self.options().get(CONF_FOLLOW_ROOMS) or []
        return {
            "on": self.on,
            "only_these_rooms": [names.get(r, "a room that's gone") for r in only] or None,
            "sees_people_leave": len(self.areas) > 1,  # it takes a second room with a sensor
            "rooms": [{"room": a.name, "sensors": a.motion, "movement_score": bool(a.scores), "lights": a.lights,
                       "knows_which_lights": bool(self.looks.get(k))} for k, a in sorted(ready.items(), key=lambda kv: kv[1].name)],
            "rooms_with_lights_but_no_motion_sensor": blind,
            "people_home": self.people(),
            "ahead": {"trips_learned_from": len(self.model.trips), "at_most": TRIPS, "guesses": len(guesses),
                      "someone_came": sum(guesses), "waits_s": AHEAD_S},
            "kept_bytes": self.model.trips.size,
            "note": "It copies the lights people use in a room, so a room starts once somebody has switched its lights on themselves. "
                    "It goes ahead of someone only on ways it has seen at least five times. Off is a dim first; moving brings it back.",
        }
