"""A circular buffer of fixed size, in memory and on disk. This is how Sunrise keeps anything that never stops
arriving (owner, 2026-12-24: "circular buffers should be the move here and additional stuff pushed to the cloud ...
the point being that we have such limited space available to us"). The rules it serves are "The box is small" in
console-integration's PRINCIPLES.md.

Every record has the same shape, so the size is known before the first one is written and never changes. When it's
full the oldest record goes, and whoever made the ring is handed it first (`on_drop`). The file is written in place,
only the records that are new since the last save: storage soldered to a board wears out by being rewritten."""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

HEADER = struct.Struct("<4sHII")  # magic, bytes a record, records it can hold, records ever added
MAGIC = b"SRG1"


class Ring:
    def __init__(self, shape: str, slots: int, on_drop: Callable[[tuple[Any, ...]], None] | None = None) -> None:
        self._row = struct.Struct(f"<{shape}")
        self.slots, self.on_drop = slots, on_drop
        self._buf = bytearray(slots * self._row.size)
        self.total = 0  # ever added; the next one goes in slot total % slots
        self._saved = 0  # total at the last save

    @property
    def size(self) -> int:
        """Bytes, full or empty, in memory and (with the header) on disk."""
        return HEADER.size + len(self._buf)

    def __len__(self) -> int:
        return min(self.total, self.slots)

    def __iter__(self) -> Iterator[tuple[Any, ...]]:
        """Oldest first."""
        for i in range(self.total - len(self), self.total):
            yield self._row.unpack_from(self._buf, (i % self.slots) * self._row.size)

    def add(self, *record: Any) -> None:
        at = (self.total % self.slots) * self._row.size
        if self.total >= self.slots and self.on_drop:
            self.on_drop(self._row.unpack_from(self._buf, at))
        self._row.pack_into(self._buf, at, *record)
        self.total += 1

    # --- on disk --------------------------------------------------------------------------------

    def load(self, path: Path) -> bool:
        """Read it back. A file that isn't exactly this ring (another shape, cut short) is left out: it starts empty."""
        try:
            raw = path.read_bytes()
            magic, size, slots, total = HEADER.unpack_from(raw)
        except (OSError, struct.error):
            return False
        if (magic, size, slots, len(raw)) != (MAGIC, self._row.size, self.slots, self.size):
            return False
        self._buf[:] = raw[HEADER.size:]
        self.total = self._saved = total
        return True

    def saving(self, path: Path) -> Callable[[], int] | None:
        """What is new, copied now, as a job that can be run off the event loop. It returns the bytes it wrote.
        None when there is nothing to write."""
        total, new = self.total, self.total - self._saved
        if not new:
            return None
        header = HEADER.pack(MAGIC, self._row.size, self.slots, total)
        rows = [((i % self.slots) * self._row.size) for i in range(self._saved, total)] if new < self.slots else None
        parts = [(at, bytes(self._buf[at:at + self._row.size])) for at in rows or ()]
        whole = bytes(self._buf)

        def write() -> int:
            if rows is None or not path.is_file() or path.stat().st_size != self.size:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_bytes(header + whole)
                tmp.replace(path)
                wrote = len(header) + len(whole)
            else:
                with path.open("r+b") as f:
                    for at, row in parts:
                        f.seek(HEADER.size + at)
                        f.write(row)
                    f.seek(0)  # last, so a power cut leaves the old count and at worst loses these
                    f.write(header)
                wrote = len(header) + sum(len(row) for _, row in parts)
            self._saved = total
            return wrote

        return write
