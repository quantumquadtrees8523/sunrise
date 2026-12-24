"""A made-up home for the movement model: seven rooms, people who walk between them, sit still for long stretches and
have habits, and Wi-Fi motion sensors with their real faults. A sensor takes one to two seconds to notice, goes on
a little after someone left, hears some of what happens behind the wall, and is blind to someone sitting still.

The faults are assumptions, set from ESPectre's own published numbers (a reading every 0.25 s; 1.0 to 2.3 s to
notice), not measured in a home. What it proves is the logic; how well it works in a real house only a house can say."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from custom_components.sunrise.movement import Movement

DOORS = {
    "bedroom": ("hall",), "bathroom": ("hall",), "office": ("hall",),
    "hall": ("bedroom", "bathroom", "office", "living"), "living": ("hall", "kitchen", "entry"),
    "kitchen": ("living",), "entry": ("living",),
}
STEP = 0.25


def way(a: str, b: str) -> list[str]:
    paths = [[a]]
    while paths:
        path = paths.pop(0)
        if path[-1] == b:
            return path
        paths += [[*path, n] for n in DOORS[path[-1]] if n not in path]
    raise ValueError((a, b))


# (hour, where to, about how many minutes, how likely): a weekday at home, with its habits
DAY = [(7.0, "bathroom", 12, 1.0), (7.3, "kitchen", 25, .95), (7.9, "office", 150, .9), (10.5, "kitchen", 6, .7), (10.7, "office", 100, .9),
       (12.5, "kitchen", 30, .95), (13.1, "living", 40, .5), (13.8, "office", 180, .9), (17.0, "living", 60, .8), (18.2, "kitchen", 45, .95),
       (19.1, "living", 150, .95), (20.4, "kitchen", 3, .6), (20.5, "living", 80, .9), (22.2, "bathroom", 10, 1.0), (22.5, "bedroom", 500, 1.0)]


@dataclass
class Person:
    rng: random.Random
    shift: float = 0.0  # hours later than DAY
    room: str = "bedroom"
    plan: list[tuple[float, str]] = field(default_factory=list)  # (when, where): one entry per room walked into
    fidget: float = 0.0
    busy: float = 0.0

    def day(self, start: float) -> None:
        at = self.plan[-1][1] if self.plan else self.room
        clock = start
        for hour, to, minutes, chance in DAY:
            if self.rng.random() > chance:
                continue
            clock = max(clock + 60, start + (hour + self.shift) * 3600 + self.rng.gauss(0, 600))
            for there in way(at, to)[1:]:
                self.plan.append((clock, there))
                clock += self.rng.uniform(3.0, 6.0)  # through a room
            at = to
            clock += minutes * 60 * self.rng.uniform(.2, .5)

    def movement(self, now: float) -> tuple[float, str | None]:
        """How much this person moves now, and the room they're about to walk into."""
        while self.plan and self.plan[0][0] <= now:
            self.room = self.plan.pop(0)[1]
            self.busy = now + self.rng.uniform(4, 40)
        soon = self.plan[0] if self.plan and self.plan[0][0] - now < 5 else None
        if soon:
            return .9, soon[1] if soon[0] - now < 1.5 else None
        if now < self.busy:
            return .85, None
        if now >= self.fidget:  # still, but nobody is a statue: something shows every few minutes
            self.fidget = now + self.rng.expovariate(1 / 420)
            self.busy = now + self.rng.uniform(1.5, 4)
        return 0.0, None


@dataclass
class Sensor:
    rng: random.Random
    score: float = 0.0
    on: bool = False
    hits: int = 0

    def feel(self, strength: float) -> None:
        self.score += (strength - self.score) * .45
        seen = min(1.0, max(0.0, self.score + self.rng.gauss(0, .03)))
        self.hits = self.hits + 1 if (seen >= .5) != self.on else 0
        if self.hits >= (5 if not self.on else 8):
            self.on, self.hits = not self.on, 0


@dataclass
class Told:
    walked_in: int = 0
    lit_before: int = 0  # there was light before they were in the room
    waited: list[float] = field(default_factory=list)  # seconds in the dark after walking in
    dark_on_someone: int = 0  # it went off with a person in the room
    dimmed_on_someone: int = 0
    glows: int = 0
    empty_s: float = 0.0  # lit with nobody there
    ticks: int = 0


class House:
    def __init__(self, people: int = 1, seed: int = 1, count: bool = True, model: Movement | None = None) -> None:
        self.rng = random.Random(seed)
        self.people = [Person(random.Random(seed * 10 + i), shift=i * .7) for i in range(people)]
        self.sensors = {room: Sensor(random.Random(seed * 100 + i)) for i, room in enumerate(DOORS)}
        self.model = model or Movement()
        self.count = people if count else None
        self.light = dict.fromkeys(DOORS, "off")  # off, glow, on, dim
        self.now = 1_800_000_000.0 - 1_800_000_000.0 % 86400
        self.told = Told()
        self._dark: dict[int, float] = {}

    def run(self, days: int) -> Told:
        """Live some days. Every quarter second while anything happens, in long steps while nothing does."""
        self.told = Told()
        for _ in range(days):
            for p in self.people:
                p.day(self.now)
            end = self.now + 86400
            while self.now < end:
                self._step()
                self.now += STEP if self._lively() else min(20.0, max(STEP, self._until()))
        return self.told

    def _until(self) -> float:
        nexts = [x for p in self.people for x in ([p.plan[0][0] - 5] if p.plan else []) + [p.fidget]]
        return max(0.0, min(nexts) - self.now)

    def _lively(self) -> bool:
        return any(p.busy > self.now or (p.plan and p.plan[0][0] - self.now < 5) for p in self.people) or any(
            s.on or s.score > .05 for s in self.sensors.values()) or any(v in ("glow", "dim") for v in self.light.values())

    def _step(self) -> None:
        was = [p.room for p in self.people]
        strength = dict.fromkeys(DOORS, 0.0)
        for p in self.people:
            much, into = p.movement(self.now)
            strength[p.room] = max(strength[p.room], much)
            for near in DOORS[p.room]:
                strength[near] = max(strength[near], much * (.42 if near == into else .28))
        for i, p in enumerate(self.people):
            if p.room != was[i]:
                self.told.walked_in += 1
                if self.light[p.room] != "off":
                    self.told.lit_before += 1
                    self.told.waited.append(0.0)
                else:
                    self._dark[i] = self.now
        for room, s in self.sensors.items():
            s.feel(strength[room])
            self.model.feel(room, s.on, s.score)
        self.told.ticks += 1
        full = {p.room for p in self.people}
        for do in self.model.tick(self.now, int(self.now % 86400 // 21600), self.count):
            before = self.light[do.room]
            self.light[do.room] = {"ahead": "glow", "light": "on", "fade": "off", "dim": "dim", "back": "on", "off": "off"}[do.what]
            self.told.glows += do.what == "ahead"
            if do.room in full:
                self.told.dark_on_someone += do.what == "off" and before != "off"
                self.told.dimmed_on_someone += do.what == "dim"
        for i, since in list(self._dark.items()):
            if self.light[self.people[i].room] != "off" or self.now - since > 30:
                self.told.waited.append(self.now - since)
                del self._dark[i]
        self.told.empty_s += STEP * sum(v != "off" for room, v in self.light.items() if room not in full) if self._lively() else 0
