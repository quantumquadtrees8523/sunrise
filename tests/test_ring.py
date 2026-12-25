"""The circular buffer everything endless is kept in: one size for good, the oldest out first, only new records written."""

from __future__ import annotations

from pathlib import Path

from custom_components.sunrise.ring import HEADER, Ring


def test_it_never_grows_and_hands_over_what_it_lets_go(tmp_path: Path) -> None:
    gone: list[tuple] = []
    ring, file = Ring("IB", 10, gone.append), tmp_path / "r.ring"
    size = ring.size
    for i in range(1000):
        ring.add(i, i % 7)
        if i % 13 == 0:
            ring.saving(file)()
            assert file.stat().st_size == size == ring.size
    assert [r[0] for r in ring] == list(range(990, 1000)) and len(ring) == 10
    assert [g[0] for g in gone] == list(range(990))


def test_only_what_is_new_is_written(tmp_path: Path) -> None:
    ring, file = Ring("IBBBBB", 4096), tmp_path / "r.ring"
    ring.add(1, 2, 3, 4, 5, 6)
    assert ring.saving(file)() == ring.size  # the first time: the whole file, at its full size
    ring.add(2, 2, 3, 4, 5, 6)
    ring.add(3, 2, 3, 4, 5, 6)
    assert ring.saving(file)() == HEADER.size + 2 * 9
    assert ring.saving(file) is None  # nothing new, nothing written


def test_it_comes_back_as_it_was_also_after_going_round(tmp_path: Path) -> None:
    ring, file = Ring("I", 5), tmp_path / "r.ring"
    for i in range(12):
        ring.add(i)
        if i in (3, 8, 11):
            ring.saving(file)()
    again = Ring("I", 5)
    assert again.load(file) and list(again) == list(ring) == [(7,), (8,), (9,), (10,), (11,)]
    again.add(12)
    again.saving(file)()
    third = Ring("I", 5)
    assert third.load(file) and list(third) == [(8,), (9,), (10,), (11,), (12,)]


def test_a_file_that_is_not_this_ring_is_left_out(tmp_path: Path) -> None:
    ring, file = Ring("I", 5), tmp_path / "r.ring"
    ring.add(1)
    ring.saving(file)()
    for bad in (b"", b"SRG1", file.read_bytes()[:-1], b"XXXX" + file.read_bytes()[4:]):
        other = tmp_path / "bad.ring"
        other.write_bytes(bad)
        fresh = Ring("I", 5)
        assert not fresh.load(other) and len(fresh) == 0
        fresh.add(9)
        fresh.saving(other)()  # and is replaced by a whole one
        assert Ring("I", 5).load(other)
    assert not Ring("II", 5).load(file) and not Ring("I", 6).load(file) and not Ring("I", 5).load(tmp_path / "none")
