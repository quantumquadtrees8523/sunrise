"""Where people are in the house and where they are heading, from the rooms' motion sensors. No Home Assistant in
here: `follow.py` feeds it and switches the lights.

Owner, 2026-12-24: "a user is walking by a room and so lights near that room get turned on pre-emptively", and "the
lights do not turn off until motion has been detected leaving the room and entering a nearby adjacent room".

- **Someone is in a room** from the moment it moves until they were seen going into another one. Sitting still
  changes nothing: there is no timer that turns the light off on somebody reading.
- **Going on** is movement starting in one room just after it was last seen in another. That is a trip. A trip starts
  the way out: a short wait, a dim that asks "still here?", then off. Movement at any point means yes.
- **Ahead of someone**: a small model on this machine says how likely each next room is. It's a table of how this house's
  own trips went (from where, through where, at what part of the day), weighed against the live movement scores
  of every room at once: walls let some movement through, so a room's score rises before anyone is in it.

It learns as it goes, a few sums at a time, from what happened next. The trips are a ring (`ring.py`): the table is
always exactly the trips in it, so old habits leave by themselves and the size never changes. Nothing raw is kept."""

from __future__ import annotations

import math
from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from .ring import Ring

MOST_ROOMS = 24
TRIPS = 4096  # the newest trips kept: about a month or two of a family's
TRIP = "IBBBBB"  # when, came from, was in, went to, how long there (s, 255 at most), part of the day
NOWHERE = 255  # came from outside, or from somewhere without a sensor

DROWNED = 0.5  # a room whose movement is under half of another's is hearing it through the wall
MOVE_S = 10.0  # movement in the next room this soon after the last one's is one person going on
LAG_S = 4.0  # a sensor may go on saying "moving" this long after someone left
PASS_S = 12.0  # through a room this quickly is passing through it
AHEAD_S = 20.0  # how long a light waits for the person it went on for
COOL_S = 60.0  # after a wrong guess, that room isn't guessed again for a while
SLOW_S = 0.7  # a score is rising when it's above what it was about this long ago
SEEN = 5  # passings-through it takes before a light goes on ahead of anyone
SURE = 0.6  # and how likely it has to be
RARE = 0.03  # a way between two rooms taken less often than this is probably two people

EMPTY_S = 15.0  # the wait after leaving, when the only person home is somewhere else
MAYBE_S = 1200.0  # when somebody may still be sitting there quietly
DIM_S = 30.0  # dimmed this long before going off, so whoever is there can move
BACKSTOP_S = 2 * 3600.0  # nothing moved for this long and nobody was seen leaving: it asks anyway
PATIENCE_MAX_S = 3600.0
COMPANY_S = 3 * 3600.0  # once someone turned out to be there after all, there are more people than are known
OOPS_S = 90.0  # a light wanted again this soon after going off shouldn't have
FORGIVE = 10  # this many right in a row, and a room that was made patient is a little less so

RATE, KEEP = 0.05, 0.001  # how fast it learns, and how strongly it's held to what it started with
START = (0.0, 1.0, 2.0, 2.0)  # bias, the habit, the next room's score, how fast that is rising


class Do(NamedTuple):
    """What the lights of a room should do: ahead, light, fade (nobody came), dim, back, off."""

    what: str
    room: str
    why: float = 0.0  # for ahead: how sure


@dataclass(slots=True)
class Room:
    known: bool = False  # its sensor answers
    raw: bool = False
    score: float = 0.0
    slow: float = 0.0  # the score a moment ago
    moving: bool = False
    last: float = -1e18  # when it last moved
    here: bool = False
    came: int = NOWHERE
    arrived: float = 0.0
    left: float = 0.0
    sure: bool = True  # that somebody really went from here into the next room
    dimmed: float = 0.0
    off: float = -1e18
    glow: float = 0.0
    cool: float = 0.0
    patience: int = 0  # each step doubles the wait after leaving
    right: int = 0


@dataclass(slots=True)
class _Guess:
    until: float
    at: int
    to: int
    x: tuple[float, ...]


def _sigmoid(v: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, v))))


def _logit(p: float) -> float:
    p = min(0.98, max(0.02, p))
    return math.log(p / (1 - p))


@dataclass
class Movement:
    only: set[str] | None = None  # the rooms whose lights this is for (None: all). The rest are only listened to
    names: list[str] = field(default_factory=list)
    rooms: dict[int, Room] = field(default_factory=dict)
    weights: list[float] = field(default_factory=lambda: list(START))
    guesses: deque[bool] = field(default_factory=lambda: deque(maxlen=200))  # did someone come?

    def __post_init__(self) -> None:
        self.trips = Ring(TRIP, TRIPS, self._dropped)
        self.ways: Counter[tuple[int | None, int | None, int, int | None]] = Counter()
        self._open: deque[_Guess] = deque(maxlen=256)
        self._asked: dict[tuple[int, int], float] = {}
        self._joined: dict[int, tuple[int, float]] = {}  # room → (from which, when)
        self._ticked = -1e18
        self._company = -1e18  # until when the number of people home isn't to be believed

    # --- rooms ----------------------------------------------------------------------------------

    def room(self, name: str) -> int | None:
        """The room's number, kept for good (the trips are written in numbers). None when there are too many rooms."""
        if name not in self.names:
            if len(self.names) >= MOST_ROOMS:
                return None
            self.names.append(name)
        i = self.names.index(name)
        self.rooms.setdefault(i, Room())
        return i

    def feel(self, name: str, moving: bool | None, score: float | None = None) -> None:
        """What a room's sensors say now. None: they don't answer, so nothing is concluded from the room."""
        if (i := self.room(name)) is None:
            return
        r = self.rooms[i]
        r.known, r.raw = moving is not None, bool(moving)
        r.score = max(0.0, min(1.0, score if score is not None else float(r.raw)))

    # --- what happened --------------------------------------------------------------------------

    def _drowned(self, i: int) -> bool:
        mine = self.rooms[i].score
        return any(o.raw and o.score * DROWNED > mine for j, o in self.rooms.items() if j != i)

    def tick(self, now: float, part: int = 0, people: int | None = None) -> list[Do]:
        """Take in what the rooms last said. `part` is the part of the day (0 to 3), `people` how many are home, if
        that's known. Call it on every change, and every second or so in between."""
        out: list[Do] = []
        self._settle(now)
        starts = []
        for b, (a, since) in list(self._joined.items()):  # someone may have walked in from `a`: they did if it's still now
            if still := not (self.rooms[a].moving or self.rooms[a].left):
                self._leave(a, now, sure=False)
            if still or now - since > MOVE_S:
                del self._joined[b]
        for i, r in self.rooms.items():
            was, r.moving = r.moving, r.known and r.raw and not self._drowned(i)
            if r.moving:
                quiet = now - r.last
                r.last = now
                if not r.here:
                    starts.append((i, True))
                elif not was and quiet >= MOVE_S and not r.left:
                    starts.append((i, False))
                if r.left and now - r.left > LAG_S:  # still moving there: not everybody left
                    out += self._stayed(i, now)
        for i, new in starts:
            if new:
                out += self._arrive(i, now, part)
            else:  # someone who was already there moved, or someone came in to them: only the second is a way out
                if (a := self._from(i, now)) is not None:
                    self._joined[i] = (a, now)
        for i, r in self.rooms.items():
            out += self._going(i, r, now, people)
        out += self._ahead(now, part)
        fade = 1 - math.exp(-max(0.0, now - self._ticked) / SLOW_S)  # by the clock: ticks don't come evenly
        for r in self.rooms.values():
            r.slow += (r.score - r.slow) * fade
        self._ticked = now
        return out

    def _from(self, to: int, now: float) -> int | None:
        """The room somebody just walked out of into this one, if there is one."""
        near = [(not r.left, r.last, r.arrived, i) for i, r in self.rooms.items()
                if i != to and r.here and r.known and now - r.last <= MOVE_S]
        return max(near)[-1] if near else None

    def _arrive(self, b: int, now: float, part: int) -> list[Do]:
        r, a = self.rooms[b], self._from(b, now)
        if a is None and now - r.off <= OOPS_S:
            self._oops(r, now)  # nobody walked in: they were here all along
        r.here, r.arrived, r.left, r.dimmed = True, now, 0.0, 0.0
        r.came = NOWHERE if a is None else a
        if r.glow:
            self.guesses.append(True)
            r.glow = 0.0
        for g in list(self._open):
            if g.to == b:
                self._learn(g.x, 1.0)
                self._open.remove(g)
        if a is not None:
            was = self.rooms[a]
            likely = self._likely(a, b)
            if self._matters(a, b):
                self._count((int(now), was.came, a, b, min(255, int(now - was.arrived)), part), 1)
                self.trips.add(int(now), was.came, a, b, min(255, int(now - was.arrived)), part)
            self._leave(a, now, sure=likely)
        return [Do("light", self.names[b])]

    def _leave(self, a: int, now: float, sure: bool) -> None:
        r = self.rooms[a]
        r.left, r.sure, r.dimmed = now, sure, 0.0

    def _stayed(self, i: int, now: float) -> list[Do]:
        r = self.rooms[i]
        asked, r.left, r.dimmed = r.dimmed, 0.0, 0.0
        if not asked:
            return []
        self._oops(r, now)
        return [Do("back", self.names[i])]

    def _oops(self, r: Room, now: float) -> None:
        r.patience, r.right = min(6, r.patience + 1), 0
        self._company = now + COMPANY_S

    def _alone(self, i: int, people: int | None, now: float) -> bool:
        """One person is home, and they have moved somewhere else since. With more people home there is no telling who
        stayed behind: counting them room by room was tried, and left somebody in the dark more often than waiting."""
        return people == 1 and now >= self._company and any(
            r.here and not r.left and r.last > self.rooms[i].last for j, r in self.rooms.items() if j != i)

    def _way(self, a: int, b: int) -> int:
        """Trips straight between two rooms, either way."""
        return self.ways[("any", None, a, b)] + self.ways[("any", None, b, a)]  # type: ignore[index]

    def wait(self, i: int, people: int | None, now: float) -> float:
        r = self.rooms[i]
        base = EMPTY_S if r.sure and self._alone(i, people, now) else MAYBE_S
        return min(PATIENCE_MAX_S, base * 2 ** r.patience)

    def _going(self, i: int, r: Room, now: float, people: int | None) -> list[Do]:
        if r.glow and now - r.glow >= AHEAD_S:
            r.glow, r.cool = 0.0, now + COOL_S
            self.guesses.append(False)
            return [Do("fade", self.names[i])]
        if not r.here or not r.known or r.moving:
            return []  # a sensor that doesn't answer never turns a light off
        if not r.left:
            if now - r.last < BACKSTOP_S and people != 0 and not self._alone(i, people, now):
                return []
            self._leave(i, now, sure=False)
        if r.dimmed:
            if now - r.dimmed < DIM_S:
                return []
            r.here, r.left, r.dimmed, r.off = False, 0.0, 0.0, now
            r.right += 1
            if r.right >= FORGIVE and r.patience:
                r.patience, r.right = r.patience - 1, 0
            return [Do("off", self.names[i])]
        if now - max(r.left, r.last) < self.wait(i, people, now):
            return []
        r.dimmed = now
        return [Do("dim", self.names[i])]

    def hand(self, name: str, on: bool, now: float) -> None:
        """Someone switched this room's lights themselves. On: they want it lit, so they're counted as there."""
        if (i := self.room(name)) is None:
            return
        r = self.rooms[i]
        if not on:
            return
        if now - r.off <= OOPS_S or r.dimmed:
            self._oops(r, now)
        if not r.here:
            r.came, r.arrived = NOWHERE, now
        r.here, r.last, r.left, r.dimmed, r.glow = True, now, 0.0, 0.0, 0.0

    def empty(self, name: str) -> None:
        """Whoever was in this room has left it dark behind them: the next one in is somebody arriving."""
        if name in self.names:
            r = self.rooms[self.names.index(name)]
            r.here, r.left, r.dimmed = False, 0.0, 0.0

    def left(self, name: str) -> float:
        """When the last person was seen leaving this room, 0 if nobody was."""
        return self.rooms[self.names.index(name)].left if name in self.names else 0.0

    def _for(self, i: int) -> bool:
        return self.only is None or self.names[i] in self.only

    def _matters(self, a: int, b: int) -> bool:
        """Whether a trip is worth keeping: in or out of a room this is for, or on from one that leads to it (how
        often people go elsewhere from there says how likely they are to come in). Other trips aren't kept."""
        return self._for(a) or self._for(b) or any(
            self._for(i) and self.ways[("any", None, a, i)] for i in range(len(self.names)))  # type: ignore[index]

    # --- the way people go ------------------------------------------------------------------------

    def _count(self, trip: tuple[int, ...], n: int) -> None:
        _, came, at, to, stayed, part = trip
        for key in ((None, None), (None, came), (part, came)):
            for went in (to, None) if stayed <= PASS_S else (None,):
                self.ways[(*key, at, went)] += n
                if self.ways[(*key, at, went)] <= 0:
                    del self.ways[(*key, at, went)]
        self.ways[("any", None, at, to)] += n  # type: ignore[index]
        if self.ways[("any", None, at, to)] <= 0:  # type: ignore[index]
            del self.ways[("any", None, at, to)]  # type: ignore[index]

    def _dropped(self, trip: tuple[int, ...]) -> None:
        self._count(trip, -1)

    def _likely(self, a: int, b: int) -> bool:
        """Whether people go straight between these two rooms here. Until there's enough to say, yes."""
        there = self._way(a, b)
        every = self.ways[(None, None, a, None)] + self.ways[(None, None, b, None)]
        return every < 40 or there / every >= RARE

    def habit(self, at: int, to: int, came: int, part: int) -> float:
        """How often someone who came this way, at this part of the day, went straight on to `to`. Each closer
        look counts for as much as it has seen."""
        p = 0.0
        for key in ((None, None), (None, came), (part, came)):
            p = (self.ways[(*key, at, to)] + 2 * p) / (self.ways[(*key, at, None)] + 2)
        return p

    # --- ahead of someone -------------------------------------------------------------------------

    def _x(self, at: int, to: int, part: int) -> tuple[float, ...]:
        there = self.rooms[to]
        return (1.0, _logit(self.habit(at, to, self.rooms[at].came, part)), there.score, max(0.0, there.score - there.slow))

    def odds(self, x: tuple[float, ...]) -> float:
        return _sigmoid(sum(w * v for w, v in zip(self.weights, x, strict=True)))

    def _next(self, at: int) -> Iterator[int]:
        for to, r in self.rooms.items():
            if to != at and r.known and self._for(to) and self.ways[(None, None, at, to)]:
                yield to

    def _ahead(self, now: float, part: int) -> list[Do]:
        out = []
        for at, r in self.rooms.items():
            if not (r.here and r.moving and now - r.arrived <= PASS_S):
                continue
            for to in self._next(at):
                there = self.rooms[to]
                if there.here or there.glow:
                    continue
                x = self._x(at, to, part)
                if now - self._asked.get((at, to), -1e18) >= 1.0:  # learn from about one look a second
                    self._asked[(at, to)] = now
                    self._open.append(_Guess(now + PASS_S, at, to, x))
                if now >= there.cool and self.ways[(None, None, at, to)] >= SEEN and (p := self.odds(x)) >= SURE:
                    there.glow = now
                    out.append(Do("ahead", self.names[to], round(p, 2)))
        return out

    def _settle(self, now: float) -> None:
        while self._open and self._open[0].until <= now:
            self._learn(self._open.popleft().x, 0.0)

    def _learn(self, x: tuple[float, ...], came: float) -> None:
        off = came - self.odds(x)
        self.weights = [max(-6.0, min(6.0, w + RATE * off * v - KEEP * (w - s)))
                        for w, v, s in zip(self.weights, x, START, strict=True)]

    # --- kept -------------------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        """The little that isn't a trip: under 3 KB however long it runs."""
        return {"rooms": self.names, "weights": [round(w, 4) for w in self.weights], "guesses": [int(g) for g in self.guesses],
                "patience": {self.names[i]: r.patience for i, r in self.rooms.items() if r.patience}}

    def restore(self, state: dict[str, Any]) -> None:
        """After the trips were loaded: count them again, and take back what was learned."""
        self.names = [str(n) for n in state.get("rooms") or []][:MOST_ROOMS]
        self.rooms = {i: Room() for i in range(len(self.names))}
        if len(w := state.get("weights") or []) == len(START):
            self.weights = [float(v) for v in w]
        self.guesses.extend(bool(g) for g in state.get("guesses") or [])
        for name, steps in (state.get("patience") or {}).items():
            if name in self.names:
                self.rooms[self.names.index(name)].patience = min(6, int(steps))
        self.ways.clear()
        for trip in self.trips:
            self._count(trip, 1)
