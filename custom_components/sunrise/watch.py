"""Watch: what in the house stopped answering. Home Assistant marks a thing `unavailable` the moment it
misses a beat; most of those are blips, a bulb switched off at the wall, or a restart. So the integration
watches at home, with no model: a thing that was answering and has been `unavailable` for DOWN_AFTER_S is
a problem, and it says so once on Home Assistant's own bus (`sunrise_problem`); when it answers again,
`sunrise_problem_cleared`. Whoever tells the household listens there. Nothing leaves the machine.

What is never raised:
- a thing that comes and goes by itself (it dropped and came back on COMES_AND_GOES different days in
  KEEP_DAYS: a lamp on a wall switch, a speaker that sleeps) until it has been gone LONG_S;
- a thing the house's own notes (memory `house.md`) say is off on purpose or unplugged, by name;
- a thing that was already unavailable when Home Assistant started: only a change from answering counts.

Several things dropping within TOGETHER_S of each other are one problem, not several: that is the Wi-Fi or
the router, and it is raised as kind `network` with their names.

A problem is {id, kind: device|network, name, area, minutes, guarded, entities, count}. `guarded` marks a
lock, alarm or garage door: nobody should try to fix one unasked."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er

from .house import guarded
from .store import Store

PROBLEM, CLEARED = "sunrise_problem", "sunrise_problem_cleared"
WATCHED = ("light", "switch", "fan", "cover", "lock", "climate", "media_player", "vacuum", "alarm_control_panel", "humidifier", "water_heater")
DOWN = "unavailable"
DOWN_AFTER_S = 10 * 60
LONG_S = 24 * 3600
TOGETHER_S = 5 * 60
TOGETHER_N = 3
COMES_AND_GOES = 3
KEEP_DAYS = 14
KEPT_EACH = 100  # times back, for each thing: one that flaps all day doesn't fill the box
ON_PURPOSE = re.compile(r"off on purpose|unplugged|off at the wall|switched off on purpose|put away|in storage", re.IGNORECASE)


class Watch:
    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass = hass
        self.store = store
        self.back: dict[str, list[int]] = {}  # thing → when it came back by itself, KEEP_DAYS at most
        self.down: dict[str, float] = {}  # thing → since when it hasn't answered
        self.told: dict[str, list[str]] = {}  # problem id → the things in it
        self._on_purpose: tuple[float, str] = (0.0, "")

    def load(self) -> None:
        self.back = {k: list(v) for k, v in (self.store.get("watch", {}) or {}).items()}

    def save(self) -> None:
        cutoff = datetime.now(UTC).timestamp() - KEEP_DAYS * 86400
        self.back = {k: kept for k, v in self.back.items() if (kept := [t for t in v if t >= cutoff][-KEPT_EACH:])}
        self.store.put("watch", self.back)

    # --- what a thing is --------------------------------------------------------------------------

    def _key(self, entity_id: str) -> str:
        """Things are watched whole: a device's entities drop together, so the device is the thing."""
        entry = er.async_get(self.hass).async_get(entity_id)
        return f"device_{entry.device_id}" if entry and entry.device_id else f"entity_{entity_id.replace('.', '_')}"

    def _entities(self, key: str) -> list[str]:
        if key.startswith("device_"):
            rows = er.async_entries_for_device(er.async_get(self.hass), key[7:])
            return sorted(e.entity_id for e in rows if e.domain in WATCHED and self.hass.states.get(e.entity_id) is not None)
        return [eid for eid in (s.entity_id for s in self.hass.states.async_all(WATCHED)) if self._key(eid) == key]

    def _describe(self, key: str) -> dict[str, Any]:
        entities = self._entities(key)
        device = dr.async_get(self.hass).async_get(key[7:]) if key.startswith("device_") else None
        entry = er.async_get(self.hass).async_get(entities[0]) if entities else None
        state = self.hass.states.get(entities[0]) if entities else None
        name = (device.name_by_user or device.name) if device else (state.name if state else key)
        area_id = (device.area_id if device else None) or (entry.area_id if entry else None)
        area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
        return {"name": name or key, "area": area.name if area else None, "entities": entities,
                "guarded": any(guarded(self.hass, e) for e in entities)}

    def _is_down(self, key: str) -> bool:
        states = [self.hass.states.get(e) for e in self._entities(key)]
        return bool(states) and all(s is not None and s.state == DOWN for s in states)

    def _comes_and_goes(self, key: str) -> bool:
        days = {datetime.fromtimestamp(t, UTC).date() for t in self.back.get(key, [])}
        return len(days) >= COMES_AND_GOES

    def _off_on_purpose(self, name: str, now: float) -> bool:
        """The house's notes name it as off on purpose (read at most once every ten minutes)."""
        if now - self._on_purpose[0] > 600:
            text = self.store.memory_read("house.md") or ""
            self._on_purpose = (now, "\n".join(line for line in text.splitlines() if ON_PURPOSE.search(line)).lower())
        return bool(name) and name.lower() in self._on_purpose[1]

    # --- hearing and telling ------------------------------------------------------------------------

    def change(self, new: State, old: State | None) -> None:
        """A watched thing changed. Only a change from answering to not answering starts the clock."""
        if new.domain not in WATCHED or old is None:
            return
        key, when = self._key(new.entity_id), new.last_changed.timestamp()
        if new.state == DOWN and old.state != DOWN:
            if key not in self.down and self._is_down(key):
                self.down[key] = when
        elif old.state == DOWN and new.state != DOWN and key in self.down:
            del self.down[key]
            self.back.setdefault(key, []).append(round(when))
            for pid, things in list(self.told.items()):
                if key in things and not any(t in self.down for t in things if t != key or len(things) == 1):
                    self._clear(pid)
                elif key in things and sum(1 for t in things if t in self.down) * 2 < len(things):
                    self._clear(pid)  # most of what dropped together is back: the network is

    def _clear(self, pid: str) -> None:
        del self.told[pid]
        self.hass.bus.async_fire(CLEARED, {"id": pid})

    def check(self, now: float) -> list[dict[str, Any]]:
        """Raise what has been gone long enough and hasn't been told. Called every minute. Returns the
        problems raised, each already fired on the bus."""
        telling = {t for things in self.told.values() for t in things}
        due = []
        for key, since in sorted(self.down.items(), key=lambda kv: kv[1]):
            if key in telling:
                continue
            if not self._is_down(key):  # it came back without a change we heard (a reload)
                del self.down[key]
                continue
            if now - since < (LONG_S if self._comes_and_goes(key) else DOWN_AFTER_S):
                continue
            what = self._describe(key)
            if not self._off_on_purpose(what["name"], now):
                due.append((key, since, what))
        if not due:
            return []
        raised = []
        first = due[0][1]
        together = [d for d in due if d[1] - first <= TOGETHER_S]
        if len(together) >= TOGETHER_N:
            names = [what["name"] for _, _, what in together]
            listed = ", ".join(names[:-1]) + " and " + names[-1]
            raised.append(({"id": f"network_{round(first)}", "kind": "network", "name": listed, "area": None, "count": len(together),
                            "minutes": round((now - first) / 60), "guarded": False,
                            "entities": [e for _, _, what in together for e in what["entities"]]}, [k for k, _, _ in together]))
            due = [d for d in due if d not in together]
        for key, since, what in due:
            raised.append(({"id": key, "kind": "device", "count": 1, "minutes": round((now - since) / 60), **what}, [key]))
        for problem, things in raised:
            self.told[problem["id"]] = things
            self.hass.bus.async_fire(PROBLEM, problem)
        return [problem for problem, _ in raised]

    def problems(self) -> list[dict[str, Any]]:
        """What is raised right now and not yet back, for a tool or a card to read."""
        return [{"id": pid, "things": [self._describe(t)["name"] for t in things]} for pid, things in self.told.items()]
