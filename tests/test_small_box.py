"""The box is small: everything Sunrise writes by itself has a cap. This fills each one far past it and weighs the
folder. A new file that keeps growing belongs in here ("The box is small", console-integration's PRINCIPLES.md)."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from homeassistant.core import Context
from homeassistant.util import dt as dt_util

from custom_components.sunrise import house, listening, store as S
from custom_components.sunrise.hand import Hand
from custom_components.sunrise.movement import TRIPS, Movement
from custom_components.sunrise.watch import Watch

ALL_TOGETHER = 6_000_000  # bytes


def test_ten_years_of_a_busy_house_fits(tmp_path: Path) -> None:
    store, now = S.Store(tmp_path), time.time()
    big = {"op": "routine_save", "target": "x", "before": "b" * 3000, "after": "a" * 3000}
    for _ in range(1500):
        store.append("changes", big)
        store.append("runs", big)
    last = store.append("changes", {**big, "target": "the last one"})
    rows = store.rows("changes")
    assert rows[-1] == last and len(rows) > 200 and all(r["op"] == "routine_save" for r in rows)  # whole lines, newest kept

    tally = house.UsageTally(store)
    for i in range(3000):
        tally.add(f"light.a_light_with_a_long_name_{i}", "on", Context(), dt_util.utcnow())
    tally.save()
    assert len(tally.data) == house.USAGE_MOST

    heard = listening.Heard(store)
    for s in range(40):
        key = f"binary_sensor.motion_{s}|on"
        heard.data["heard"][key] = [round(now - i * 130) for i in range(3000)][::-1]
        heard.data["pairs"][f"{key}>light.{s}|on"] = [[ts, 9] for ts in heard.data["heard"][key][::2]]
    heard.save()
    assert sum(len(v) for v in heard.data["heard"].values()) <= listening.MOST_ALL + 40
    for key, hits in heard.data["pairs"].items():  # still half of the times, whatever was let go
        assert abs(len(hits) / len(heard.data["heard"][key.split(">")[0]]) - .5) < .02

    hand = Hand(SimpleNamespace(), store)
    hand.data["overruled"] = [{"at": now, "thing": "light.a", "kept": "off", "routine": "automation.b", "name": "c", "source": "d", "after_min": 3}] * 9000
    hand.save()
    watch = Watch(SimpleNamespace(), store)
    watch.back = {f"device_{i}": [now] * 5000 for i in range(50)}
    watch.save()

    move = Movement()
    for i in range(TRIPS * 3):
        move.trips.add(i, 0, 1, 2, 3, 0)
    move.trips.saving(tmp_path / "movement.ring")()

    sizes = {p.name: p.stat().st_size for p in tmp_path.iterdir() if p.is_file()}
    assert sum(sizes.values()) < ALL_TOGETHER, sizes
    assert not [n for n in sizes if n.endswith(".tmp")]


def test_nothing_new_is_nothing_written(tmp_path: Path) -> None:
    store = S.Store(tmp_path)
    store.put("usage", {"a": 1})
    before = (tmp_path / "usage.json").stat().st_ino
    store.put("usage", {"a": 1})
    assert (tmp_path / "usage.json").stat().st_ino == before
    store.put("usage", {"a": 2})
    assert store.get("usage", {}) == {"a": 2}
