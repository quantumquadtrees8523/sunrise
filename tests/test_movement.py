"""Who is where and where they're heading (movement.py): by hand for each rule, then weeks in a made-up home
(simulated_house.py). The numbers asked for here are floors well under what it does, so they catch it getting worse."""

from __future__ import annotations

import sys

import pytest

from custom_components.sunrise import movement as M
from custom_components.sunrise.movement import Movement

from .simulated_house import House


class Walk:
    """Drive the model a quarter second at a time."""

    def __init__(self, *rooms: str, people: int | None = 1) -> None:
        self.m, self.now, self.people, self.did = Movement(), 1000.0, people, []
        for room in rooms:
            self.m.feel(room, False, 0.0)

    def go(self, seconds: float, **moving: float) -> list[tuple[str, str]]:
        """These rooms move, at this score, for so long; the rest are still. What the lights were told."""
        out = []
        for room in self.m.names:
            if room in moving:
                self.m.feel(room, moving[room] >= .5, moving[room])
            elif self.m.rooms[self.m.names.index(room)].known:
                self.m.feel(room, False, 0.0)
        for _ in range(int(seconds * 4)):
            self.now += .25
            out += [(d.what, d.room) for d in self.m.tick(self.now, 0, self.people)]
        self.did += out
        return out


def test_off_only_after_going_into_the_next_room_with_a_dim_in_between() -> None:
    w = Walk("den", "hall")
    assert w.go(5, den=.9) == [("light", "den")]
    assert w.go(3600) == []  # an hour of sitting still is not leaving
    w.go(3, den=.9)
    assert w.go(3, hall=.9) == [("light", "hall")]
    assert w.go(M.EMPTY_S + 1) == [("dim", "den")]
    assert w.go(M.DIM_S + 1) == [("off", "den")]


def test_moving_while_it_is_dimmed_brings_it_back_and_makes_the_room_more_patient() -> None:
    w = Walk("den", "hall")
    w.go(5, den=.9), w.go(3, hall=.9), w.go(M.EMPTY_S + 1)
    assert w.did[-1] == ("dim", "den")
    assert w.go(1, den=.9) == [("back", "den")]
    assert w.m.rooms[0].patience == 1
    w.go(5, hall=.9)
    assert ("dim", "den") not in w.go(M.EMPTY_S * 2)  # and until it's known who else is here, it waits much longer
    assert ("dim", "den") in w.go(M.MAYBE_S * 2)


@pytest.mark.parametrize("people", [2, None])
def test_with_others_home_leaving_waits_long_enough_for_someone_sitting_there(people: int | None) -> None:
    w = Walk("den", "hall", people=people)
    w.go(5, den=.9), w.go(3, hall=.9)
    assert w.go(M.MAYBE_S - 60) == []
    assert ("dim", "den") in w.go(120)


def test_a_wall_is_not_a_door() -> None:
    """The next room hears the movement through the wall: weaker, so nobody is there."""
    w = Walk("den", "bath")
    assert w.go(20, den=.95, bath=.4) == [("light", "den")]
    w.m.feel("bath", True, .45)  # even when its own sensor calls that movement
    w.m.feel("den", True, .95)
    assert w.m.tick(w.now + 1, 0, 1) == [] and not w.m.rooms[1].here


def test_a_sensor_that_stops_answering_turns_nothing_off() -> None:
    w = Walk("den", "hall")
    w.go(5, den=.9), w.go(3, hall=.9)
    w.m.feel("den", None)
    assert w.go(3 * M.BACKSTOP_S / 2) and ("off", "den") not in w.did and ("dim", "den") not in w.did


def test_nobody_moving_for_hours_is_asked_about_too() -> None:
    w = Walk("den", "hall")
    w.go(5, den=.9)
    assert w.go(M.BACKSTOP_S - 60) == []
    assert w.go(M.MAYBE_S + 120) == [("dim", "den"), ("off", "den")]


def _walks(w: Walk, n: int, to: str = "bath") -> None:
    for _ in range(n):
        w.go(4, den=.9), w.go(3, hall=.9), w.go(30, **{to: .9}), w.go(300), w.go(3, **{to: .9}), w.go(3, hall=.9), w.go(20, den=.9), w.go(300)


def test_ahead_only_on_a_way_it_has_seen_often_enough_and_it_goes_out_if_nobody_comes() -> None:
    w = Walk("den", "hall", "bath", "office")
    _walks(w, 3)
    assert "ahead" not in {what for what, _ in w.did}
    _walks(w, 15)
    w.did.clear()
    w.go(4, den=.9)
    first = w.go(3, hall=.9)
    assert ("ahead", "bath") in first and ("ahead", "office") not in first
    assert ("light", "bath") in w.go(3, bath=.9)  # it came true
    w.go(300), w.go(3, bath=.9), w.go(3, hall=.9), w.go(60, den=.9), w.go(120), w.go(4, den=.9)
    w.did.clear()
    w.go(3, hall=.9)
    assert ("fade", "bath") in w.go(M.AHEAD_S + 5)  # this time they stopped in the hall
    assert w.m.guesses[-1] is False


def test_for_one_room_only_trips_about_it_are_kept() -> None:
    house = House(1, 1)
    house.model.only = {"bedroom"}
    house.run(8)
    m = house.model
    kept = {(m.names[t[2]], m.names[t[3]]) for t in m.trips}
    assert ("hall", "bedroom") in kept and ("bedroom", "hall") in kept
    assert all("bedroom" in trip or trip[0] == "hall" for trip in kept)  # from the hall: it leads there
    assert all(m.names[g.to] == "bedroom" for g in m._open)


def test_a_habit_that_stops_is_forgotten_with_its_trips() -> None:
    m = Movement()
    for room in "abc":
        m.room(room)
    for i in range(M.TRIPS):
        m._count(t := (i, M.NOWHERE, 0, 1, 5, 0), 1), m.trips.add(*t)
    assert m.habit(0, 1, M.NOWHERE, 0) > .99
    for i in range(M.TRIPS):
        m._count(t := (i, M.NOWHERE, 0, 2, 5, 0), 1), m.trips.add(*t)
    assert m.habit(0, 1, M.NOWHERE, 0) == 0 and m.habit(0, 2, M.NOWHERE, 0) > .99
    assert all(m.names[k[3]] == "c" for k in m.ways if k[3] is not None)  # nothing of the old way is left counted


def test_it_picks_up_after_a_restart_where_it_was() -> None:
    w = Walk("den", "hall", "bath", "office")
    _walks(w, 15)
    again = Movement()
    again.trips.__dict__.update({k: v for k, v in w.m.trips.__dict__.items() if k != "on_drop"})
    again.restore(w.m.state())
    assert again.ways == w.m.ways and again.names == w.m.names
    assert again.weights == pytest.approx(w.m.weights, abs=1e-3)


def test_a_house_with_more_rooms_than_it_keeps_leaves_the_rest_alone() -> None:
    m = Movement()
    for i in range(M.MOST_ROOMS + 10):
        m.feel(f"room {i}", True, .9)
    assert len(m.rooms) == M.MOST_ROOMS and len(m.tick(1.0)) == M.MOST_ROOMS


# --- weeks in a made-up home ----------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2])
def test_a_month_alone_never_in_the_dark(seed: int) -> None:
    house = House(1, seed)
    house.run(10)
    told = house.run(14)
    assert told.dark_on_someone == 0
    assert told.lit_before / told.walked_in > .4  # there was light before they walked in
    assert max(told.waited) <= 3 and sorted(told.waited)[len(told.waited) // 2] <= 1  # else within about a second
    right = house.model.guesses
    assert len(right) > 100 and sum(right) / len(right) > .85


@pytest.mark.parametrize("counted", [True, False])
def test_two_people_and_the_one_sitting_still_keeps_their_light(counted: bool) -> None:
    house = House(2, 2, counted)
    house.run(7)
    told = house.run(14)
    assert told.dark_on_someone <= 14  # in two weeks of hours-long sitting still; each dims first, and moving stops it
    assert told.lit_before / told.walked_in > .5 and max(told.waited) <= 3


def test_what_it_keeps_stays_the_size_it_was() -> None:
    m = Movement()
    for i in range(M.MOST_ROOMS):
        m.room(f"a room with quite a long name {i}")
    size = m.trips.size
    for i in range(3 * M.TRIPS):
        m._count(t := (i, i * 7 % 24, i * 5 % 24, i * 11 % 24, i % 13, i % 4), 1)
        m.trips.add(*t)
    assert m.trips.size == size < 40_000
    assert len(m.ways) <= 7 * M.TRIPS and sys.getsizeof(m.ways) < 3_000_000
    assert m._open.maxlen and m.guesses.maxlen
