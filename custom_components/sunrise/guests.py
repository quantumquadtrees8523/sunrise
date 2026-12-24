"""Who is here for a stay: the accounts whoever invites people (Console) says are guests.

Home Assistant has administrators, users and read-only users, and no guests. A guest is an ordinary user to it, so
they can use the house like anyone; what they can't do is held in access.py. The list is kept here, so a restart
doesn't make a guest a member until somebody says it again.

When a guest's account goes, the routines they made go with it: "when I come home" means nothing once they've left.
Each is one change in the log, so an administrator can bring it back. A guest who becomes a member keeps theirs."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import access as A
from . import routines
from .store import Store

_LOGGER = logging.getLogger(__name__)
KEY = "house_guests"


class Guests:
    def __init__(self, hass: HomeAssistant, store: Store) -> None:
        self.hass, self.store = hass, store
        self.ids: set[str] = set()
        self._one = asyncio.Lock()

    def load(self) -> None:
        self.ids.update(self.store.get(KEY, []) or [])

    async def _save(self) -> None:
        await self.hass.async_add_executor_job(self.store.put, KEY, sorted(self.ids))

    async def mark(self, user_id: str, guest: bool) -> None:
        """This account is a guest's from now on, or isn't any more."""
        async with self._one:
            if (user_id in self.ids) is guest:
                return
            (self.ids.add if guest else self.ids.discard)(user_id)
            await self._save()

    async def tidy(self) -> int:
        """Forget guests whose account is gone, and take their routines out. Returns how many routines went."""
        async with self._one:
            gone = {one for one in self.ids if await self.hass.auth.async_get_user(one) is None}
            removed = 0
            for user_id in gone:
                try:
                    removed += await routines.remove_made_by(self.hass, self.store, user_id)
                except HomeAssistantError as error:  # still on the list, so the next start tries again
                    _LOGGER.warning("Sunrise: couldn't take out the routines of a guest who left (%s)", error)
                    continue
                self.ids.discard(user_id)
            if gone:
                await self._save()
            return removed


def shared(hass: HomeAssistant, guests: Guests) -> None:
    """Where access.role looks."""
    hass.data[A.GUESTS] = guests.ids
