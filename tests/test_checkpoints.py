"""Checkpoints (house.backup) with Home Assistant's own backup manager, nothing stood in: what one holds, where it
is kept, and that it's encrypted with the household's backup key exactly when Home Assistant has one."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .conftest import call, setup_integration


async def _backups(hass: HomeAssistant):
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()
    from homeassistant.components.backup.const import DATA_MANAGER  # noqa: PLC0415

    return hass.data[DATA_MANAGER]


def _inside(path: Path) -> tuple[dict, list[str]]:
    """The backup's own description, and the names of what it holds."""
    with tarfile.open(path) as outer:
        meta = json.load(outer.extractfile("./backup.json"))
        return meta, outer.getnames()


def _held(path: Path, password: str | None) -> list[str]:
    """What the checkpoint's Home Assistant part holds, opened the way Home Assistant opens it."""
    from securetar import SecureTarArchive, SecureTarFile  # noqa: PLC0415

    with SecureTarArchive(path, "r", password=password) as archive:
        inner = archive.tar.extractfile("homeassistant.tar.gz")
        with SecureTarFile(path, gzip=True, password=password, fileobj=inner) as tar:
            return tar.getnames()


async def test_a_checkpoint_uses_the_households_key_and_says_whether_it_is_encrypted(hass: HomeAssistant) -> None:
    await setup_integration(hass)
    manager = await _backups(hass)
    assert (await call(hass, "memory_write", {"name": "house.md", "text": "# House\n2026-11-28: two floors.", "reason": "r"})).data["commit"]

    # No key yet (a fresh box): made all the same, kept here, and it says plainly it isn't encrypted.
    plain = (await call(hass, "backup", {"op": "create"})).data
    assert plain["confirmed"] and plain["encrypted"] is False and "no backup encryption key" in plain["note"], plain
    assert "/config/backups" in plain["where"] and "memory" in plain["holds"]
    files = sorted(Path(hass.config.path("backups")).glob("*.tar"))
    assert len(files) == 1
    meta, names = _inside(files[0])
    assert meta["protected"] is False and "homeassistant.tar.gz" in names
    assert any("sunrise/memory/house.md" in n for n in _held(files[0], None))  # readable by anyone with the file

    # The household's key is set (what Console's recovery code does): the next checkpoint is locked with it.
    manager.config.update(create_backup={"password": "ABCD-EFGH-JKLM"})
    locked = (await call(hass, "backup", {"op": "create"})).data
    assert locked["confirmed"] and locked["encrypted"] is True and "note" not in locked, locked
    assert "encryption key" in locked["restore"]
    new = [f for f in Path(hass.config.path("backups")).glob("*.tar") if f not in files]
    meta, _ = _inside(new[0])
    assert meta["protected"] is True
    from homeassistant.components.backup.util import validate_password  # noqa: PLC0415  (Home Assistant's own check)

    assert validate_password(new[0], "ABCD-EFGH-JKLM") and not validate_password(new[0], "WRONG-CODE")
    held = _held(new[0], "ABCD-EFGH-JKLM")
    assert any("sunrise/memory/house.md" in n for n in held), held[:20]  # Sunrise's memory is in it
    assert not any(n.endswith(".tar") and "backups/" in n for n in held)  # earlier checkpoints are never nested in it

    # op=list says which ones are locked.
    rows = {r["id"]: r for r in (await call(hass, "backup", {"op": "list"})).data["backups"]}
    assert rows[locked["backup"]["id"]]["encrypted"] is True and rows[plain["backup"]["id"]]["encrypted"] is False
    assert all(r["on_this_machine"] for r in rows.values())

    # The owner set Home Assistant not to encrypt backups kept on this system: it says that, not "no key".
    manager.config.update(agents={"backup.local": {"protected": False}})
    again = (await call(hass, "backup", {"op": "create"})).data
    assert again["encrypted"] is False and "set not to encrypt backups kept on this system" in again["note"]
