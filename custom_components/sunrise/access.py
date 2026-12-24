"""What an agent may touch through Sunrise: never more than Home Assistant's own Assist would let it.

Who is asking, in Home Assistant's own terms (`role`):

- admin: a signed-in administrator. Every tool, within the rules below.
- member: a signed-in non-administrator whom Home Assistant lets control things (Settings -> People, not
  an administrator). The same as Assist would do for them: switch what's exposed (`act`), and read what's
  exposed (house_map, usage, skills, memory, its history). They may make routines, and see, change and
  remove the ones they made (routines.theirs). They may write memory files that are theirs or
  the household's (house.md, log.md, playbooks/...), never another person's (owner.md, reply-style.md,
  `*-<their first name>.md`, `people/<first name>/...`). Everything else needs an administrator.
- guest: a member whose account is on the list of people here for a stay (guests.py). They use the house as a
  member does (owner, 2026-12-24: "guest only has read and use", "guests can unlock"): switch what's exposed, a
  lock too, after the same yes as anyone. They make routines of their own, which go when their account does. They
  don't read or write the household's notes, or see how the house is used.
- viewer: a signed-in account Home Assistant lets only read (a read-only user), or one it doesn't know. It
  can look at what's exposed and read the skills; `act` asks Home Assistant, which lets it switch nothing.
- speaker: nobody signed in (a voice satellite, or one of Home Assistant's own unattended runs). It acts
  for the household: switches what's exposed, reads, keeps notes, and never changes the setup (`Spec.setup`).

The rules for everyone:

- Switching things (`act`) needs the thing exposed to the assistant that's asking (Settings -> Voice
  assistants -> Expose), the same list Assist's own tools follow, and, for a signed-in non-administrator,
  Home Assistant's own permission to control it. An action Home Assistant keeps for administrators
  (restart, reload, ...) stays theirs.
- Changing the house's setup (names, rooms, device fixes, adding devices, undo, checkpoints, updates, skills,
  other people's routines) needs a signed-in administrator.
- House rules (rules.py): what an administrator said only administrators may do is refused to everyone else.
- Reading: by default an administrator's and a speaker's read tools also see things that aren't exposed,
  so diagnosis can say why something dropped off. The owner can turn that off in Sunrise's options
  (CONF_READ_UNEXPOSED). A member, guest or viewer always sees only what's exposed.

Sunrise's own checks (a yes for locks, alarms and garage doors; admin-only for the setup) only ever add
to these. Nothing here changes what is exposed or who may do what: that stays the owner's, in Home
Assistant's own settings.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import llm
from homeassistant.util.hass_dict import HassKey

DEFAULT_ASSISTANT = "conversation"  # what the MCP Server and Assist itself pass

ADMIN, MEMBER, GUEST, VIEWER, SPEAKER = "admin", "member", "guest", "viewer", "speaker"
_RANK = {VIEWER: 0, GUEST: 1, MEMBER: 2, ADMIN: 3}
GUESTS: HassKey[set[str]] = HassKey("sunrise_guests")  # the user ids of guests (guests.py keeps it)
# The owner's own memory files, by the skills' naming (learn-the-house, match-my-style).
OWNER_FILES = ("owner.md", "reply-style.md")

# Set for the length of one tool call when the owner keeps unexposed things private; None means "see everything".
_view: ContextVar[Callable[[str], bool] | None] = ContextVar("sunrise_view", default=None)


def exposed(hass: HomeAssistant, assistant: str | None, entity_id: str) -> bool:
    """Home Assistant's own answer to "may this assistant use this thing?". Unreadable settings mean no."""
    from homeassistant.components.homeassistant.exposed_entities import async_should_expose  # noqa: PLC0415

    try:
        return async_should_expose(hass, assistant or DEFAULT_ASSISTANT, entity_id)
    except KeyError:  # the exposure settings aren't loaded: fail closed
        return False


def seen(entity_id: str) -> bool:
    """Whether the read tools may show this thing in the current call."""
    only = _view.get()
    return only is None or only(entity_id)


def device_seen(hass: HomeAssistant, device_id: str) -> bool:
    """A device shows when any of its things may be shown (always, when nothing is kept private)."""
    if _view.get() is None:
        return True
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    return any(seen(e.entity_id) for e in er.async_entries_for_device(er.async_get(hass), device_id))


@contextmanager
def view(only: Callable[[str], bool] | None) -> Iterator[None]:
    token = _view.set(only)
    try:
        yield
    finally:
        _view.reset(token)


def speaker(ctx: llm.LLMContext) -> bool:
    """Nobody is signed in: a voice speaker or another of Home Assistant's own pipelines."""
    return not (ctx.context and ctx.context.user_id)


async def _user(hass: HomeAssistant, ctx: llm.LLMContext):
    return await hass.auth.async_get_user(ctx.context.user_id) if not speaker(ctx) else None


async def role(hass: HomeAssistant, ctx: llm.LLMContext) -> str:
    """admin, member, guest, viewer or speaker (the module's docstring says what each may do)."""
    if speaker(ctx):
        return SPEAKER
    user = await _user(hass, ctx)
    if user is None or not user.is_active:
        return VIEWER
    if user.is_admin:
        return ADMIN
    if not user.permissions.access_all_entities(POLICY_CONTROL):
        return VIEWER
    return GUEST if user.id in hass.data.get(GUESTS, ()) else MEMBER


def may(who: str, needs: str) -> bool:
    """Whether a signed-in admin, member, guest or viewer may make a call that needs `needs`."""
    return _RANK.get(who, -1) >= _RANK[needs]


async def controls(hass: HomeAssistant, ctx: llm.LLMContext) -> Callable[[str], bool] | None:
    """Home Assistant's own permission for this person to control each thing (Assist's service calls are
    checked the same way). None: no check, for an administrator or when nobody is signed in."""
    if speaker(ctx):
        return None
    user = await _user(hass, ctx)
    if user is None or not user.is_active:
        return lambda entity_id: False
    if user.is_admin:
        return None
    return lambda entity_id: user.permissions.check_entity(entity_id, POLICY_CONTROL)


def _first(name: str | None) -> str:
    words = (name or "").split()
    return re.sub(r"[^a-z0-9]", "", words[0].lower()) if words else ""


async def memory_owner(hass: HomeAssistant, name: str, asker: str | None = None) -> tuple[str, str] | None:
    """Whose memory file this is, as (user id, name): owner.md and reply-style.md are the owner's;
    `<anything>-<first name>.md` and `people/<first name>...` are that person's (the asker first, when two
    people share a first name). None: the household's (house.md, log.md, playbooks/..., anything not named
    for a person)."""
    users = [u for u in await hass.auth.async_get_users() if not u.system_generated]
    path = name.strip().lower().lstrip("/")
    if path in OWNER_FILES:
        owner = next((u for u in users if u.is_owner), None)
        return (owner.id, owner.name or "the owner") if owner else ("owner", "the owner")
    stem = path.rsplit("/", 1)[-1].removesuffix(".md")
    for user in sorted(users, key=lambda u: u.id != asker):
        first = _first(user.name)
        if first and (stem.endswith(f"-{first}") or path.startswith((f"people/{first}/", f"people/{first}.md"))):
            return user.id, user.name or first
    return None


def own_file_hint(name: str | None) -> str:
    """A file a person's own notes can go in: named with their first name."""
    return f"reply-style-{_first(name) or 'yourname'}.md"


def asking_from(hass: HomeAssistant, ctx: llm.LLMContext) -> str | None:
    """The room of the device the request came from (a voice speaker says which it is), if it has one."""
    if not ctx.device_id or not (device := dr.async_get(hass).async_get(ctx.device_id)):
        return None
    area_id = dr.async_get_effective_area_id(hass, device) if hasattr(dr, "async_get_effective_area_id") else device.area_id
    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    return area.name if area else None
