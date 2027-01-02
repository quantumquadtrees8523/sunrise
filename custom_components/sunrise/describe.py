"""One device, or one app, in full: everything it has, what each thing reads now, and what each thing accepts.

Nothing here is written for a maker or a model. What a thing accepts comes from Home Assistant's own record of its
actions (each says which kinds of thing it is for, and which features they need) and from the thing itself (the
inputs a TV lists, the modes a thermostat has, how far a number goes). So a device nobody here has heard of reads
the same way as a lamp.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .access import device_seen, seen
from .const import DOMAIN

FULL = 4  # devices told in full at once; more than that are listed by name
LISTED = 40  # names in a list
OPTIONS = 60  # choices of one thing
THINGS = 80  # things of one device

# What one field of an action can be, in the thing's own words: the attribute that lists the choices.
CHOICES = {
    "source": "source_list", "sound_mode": "sound_mode_list", "hvac_mode": "hvac_modes", "preset_mode": "preset_modes",
    "fan_mode": "fan_modes", "swing_mode": "swing_modes", "swing_horizontal_mode": "swing_horizontal_modes", "effect": "effect_list",
    "option": "options", "fan_speed": "fan_speed_list", "operation_mode": "operation_list", "mode": "available_modes",
    "tone": "available_tones", "activity": "activity_list",
}  # fmt: skip
# ... and the attributes with its lowest, highest and step.
RANGES = {
    "value": ("min", "max", "step"), "temperature": ("min_temp", "max_temp", "target_temp_step"),
    "target_temp_low": ("min_temp", "max_temp", "target_temp_step"), "target_temp_high": ("min_temp", "max_temp", "target_temp_step"),
    "humidity": ("min_humidity", "max_humidity", "target_humidity_step"),
    "color_temp_kelvin": ("min_color_temp_kelvin", "max_color_temp_kelvin", None), "percentage": (None, None, "percentage_step"),
}  # fmt: skip
# Attributes that are told another way, say nothing to anyone, or are nobody's business: where someone is, and
# addresses and tokens that open a picture.
_QUIET = {"friendly_name", "icon", "supported_features", "device_class", "state_class", "attribution", "assumed_state", "restored", "editable",
          "unit_of_measurement", "entity_id", "supported_color_modes", "hs_color", "xy_color", "id", "user_id", "source_type", "mode"} | set(CHOICES.values()) | {
              a for three in RANGES.values() for a in three if a}  # fmt: skip
_PRIVATE = re.compile(r"token|passw|secret|credential|(^|_)key($|_)|picture|url|latitude|longitude|gps|(^|_)ip($|_)|mac_|ssid", re.IGNORECASE)
_FILLER = {"the", "my", "our", "a", "an", "in", "of", "on", "and", "device", "app"}
_ALSO = {"tv": ("television", "tele"), "speaker": ("speakers",), "climate": ("thermostat", "heating"), "vacuum": ("robot", "hoover"),
         "cover": ("blind", "blinds", "shade", "shades", "curtain", "curtains"), "lock": ("door",), "camera": ("cam",), "light": ("lamp", "bulb")}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _FILLER]


def _fits(wanted: Any, features: int) -> bool:
    """Home Assistant's rule: any one of the features listed is enough, and a group counts when all of it is there."""
    return not wanted or any(isinstance(one, int) and features & one == one for one in wanted)


def _takes(target: Any, st: State, platform: str | None) -> bool:
    """Whether an action is for a thing like this one."""
    wanted = (target or {}).get("entity") if isinstance(target, dict) else None
    for one in wanted if isinstance(wanted, list) else [wanted] if isinstance(wanted, dict) else []:
        domains, kinds = one.get("domain") or [], one.get("device_class") or []
        domains = [domains] if isinstance(domains, str) else domains
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if one.get("integration") and one["integration"] != platform:
            continue
        if not domains and not one.get("integration"):
            continue
        if (domains and st.domain not in domains) or (kinds and st.attributes.get("device_class") not in kinds):
            continue
        if _fits(one.get("supported_features"), int(st.attributes.get("supported_features") or 0)):
            return True
    return False


def _has(wanted: Any, st: State) -> bool:
    """Whether a field of an action is for this thing (its `filter`)."""
    if not isinstance(wanted, dict):
        return True
    if wanted.get("supported_features") and not _fits(wanted["supported_features"], int(st.attributes.get("supported_features") or 0)):
        return False
    for name, values in (wanted.get("attribute") or {}).items():
        has = st.attributes.get(name)
        if not set(map(str, has if isinstance(has, list | tuple | set) else [has])) & set(map(str, values)):
            return False
    return True


def _few(values: Any) -> list[Any]:
    values = [v if isinstance(v, int | float | bool) else str(v)[:80] for v in values]
    return values if len(values) <= OPTIONS else [*values[:OPTIONS], f"... and {len(values) - OPTIONS} more"]


def _value(name: str, field: dict[str, Any], st: State) -> Any:
    """What one field takes on this thing: its own choices, how far it goes, or in general."""
    selector = field.get("selector") if isinstance(field.get("selector"), dict) else {}
    kind, more = next(iter(selector.items()), ("text", None))
    more = more if isinstance(more, dict) else {}
    attribute = CHOICES.get(name) or (f"{more.get('attribute')}s" if kind == "state" and more.get("attribute") else None)
    if attribute and isinstance(choices := st.attributes.get(attribute), list | tuple) and choices:
        return _few(choices)
    if name in RANGES or kind in ("number", "color_temp"):
        low, high, step = (st.attributes.get(a) if a else None for a in RANGES.get(name, (None, None, None)))
        low, high, step = (own if own is not None else more.get(k) for own, k in ((low, "min"), (high, "max"), (step, "step")))
        if low is not None and high is not None:
            return f"{low} to {high}" + (f" in steps of {step}" if isinstance(step, int | float) and step != 1 else "")
        return "a number"
    if kind == "boolean":
        return "true or false"
    if kind == "select":
        return _few([o.get("value") if isinstance(o, dict) else o for o in more.get("options") or []][:12])
    return {"color_rgb": "[red, green, blue], each 0 to 255", "object": "an object", "time": "HH:MM:SS", "date": "YYYY-MM-DD",
            "duration": "HH:MM:SS", "constant": more.get("value", True)}.get(kind, "text")


def _fields(description: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """An action's own fields, without the ones Home Assistant folds away as advanced."""
    return {name: field for name, field in (description.get("fields") or {}).items()
            if isinstance(field, dict) and "fields" not in field and not field.get("advanced")}


async def accepts(hass: HomeAssistant, st: State, platform: str | None) -> dict[str, Any]:
    """{action: {field: what it takes}} for one thing, from Home Assistant's own record of its actions."""
    out: dict[str, Any] = {}
    for domain, services in (await async_get_all_descriptions(hass)).items():
        if domain not in (st.domain, platform):
            continue
        for service, description in services.items():
            if _takes(description.get("target"), st, platform):
                out[f"{domain}.{service}"] = {name + ("" if field.get("required") else "?"): _value(name, field, st)
                                              for name, field in _fields(description).items() if _has(field.get("filter"), st)}
    return out


def reads(st: State) -> dict[str, Any]:
    """What else a thing says about itself now, beyond its state."""
    out = {}
    for name, value in st.attributes.items():
        if name in _QUIET or _PRIVATE.search(name) or value is None:
            continue
        if isinstance(value, str) and not value.startswith(("http://", "https://", "/api/")):
            out[name] = value[:160]
        elif isinstance(value, bool | int | float):
            out[name] = value
        elif isinstance(value, list | tuple) and 0 < len(value) <= 8 and all(isinstance(v, str | int | float) for v in value):
            out[name] = [v[:80] if isinstance(v, str) else v for v in value]
        if len(out) == 14:
            break
    if isinstance(level := st.attributes.get("brightness"), int | float):
        out.pop("brightness", None)
        out["brightness_pct"] = round(level * 100 / 255)
    return out


def _kind(ent: er.RegistryEntry | None) -> str | None:
    return {"config": "setting", "diagnostic": "diagnostic"}.get(ent.entity_category.value) if ent and ent.entity_category else None


def _entry_ids(dev: dr.DeviceEntry) -> set[str]:
    return {dev.config_entry_id} if dev.config_entry_id else set()


class _House:
    """The registries, read once for one answer."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.ents, self.devs, self.areas = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)

    def room(self, area_id: str | None) -> str | None:
        return area.name if area_id and (area := self.areas.async_get_area(area_id)) else None

    def name(self, ent: er.RegistryEntry) -> str:
        st = self.hass.states.get(ent.entity_id)
        return str((st and st.attributes.get("friendly_name")) or ent.name or ent.original_name or ent.entity_id)

    def things(self, dev: dr.DeviceEntry) -> list[er.RegistryEntry]:
        return [e for e in er.async_entries_for_device(self.ents, dev.id, include_disabled_entities=True) if seen(e.entity_id)]

    def entries(self, dev: dr.DeviceEntry) -> list[ConfigEntry]:
        return [e for x in _entry_ids(dev) if (e := self.hass.config_entries.async_get_entry(x))]

    def rooms(self, dev: dr.DeviceEntry) -> set[str]:
        return {r for r in (self.room(dev.area_id), *(self.room(e.area_id) for e in self.things(dev))) if r}

    def devices(self) -> list[dr.DeviceEntry]:
        return [d for d in self.devs.devices if device_seen(self.hass, d.id)]


def _hay(house: _House, dev: dr.DeviceEntry) -> set[str]:
    """Every word this device could fairly be called by."""
    words = [dev.name_by_user or "", dev.name or "", dev.manufacturer or "", dev.model or "", *house.rooms(dev)]
    words += [f"{e.domain} {e.title}" for e in house.entries(dev)]
    kinds: set[str] = set()
    for ent in house.things(dev):
        words.append(house.name(ent))
        if not ent.entity_category:
            st = house.hass.states.get(ent.entity_id)
            kinds |= {ent.domain, str((st and st.attributes.get("device_class")) or "")}
    words += [*kinds, *(w for k in kinds for w in _ALSO.get(k, ()))]
    return set(_words(" ".join(words).replace("_", " ")))


def find(house: _House, name: str, room: str) -> tuple[list[dr.DeviceEntry], list[er.RegistryEntry | State]]:
    """The devices somebody means, and things that belong to no device, by the words they use: exactly so first."""
    said, where = name.strip().lower(), room.strip().lower()
    devices = [d for d in house.devices() if not where or where in {r.lower() for r in house.rooms(d)}]
    loose = [st for st in house.hass.states.async_all() if seen(st.entity_id) and not ((e := house.ents.async_get(st.entity_id)) and e.device_id)
             and (not where or (e and (house.room(e.area_id) or "").lower() == where))]  # fmt: skip
    if not said:
        return devices, loose if where else []
    by_id = house.ents.async_get(said)
    if by_id and by_id.device_id and seen(said):
        return [d for d in devices if d.id == by_id.device_id], []
    exact = [d for d in devices if said in {d.id.lower(), (d.name_by_user or "").lower(), (d.name or "").lower()}]
    exact_loose = [st for st in loose if said in (st.entity_id, st.name.lower())]
    if exact or exact_loose:
        return exact, exact_loose
    if called := [d for d in devices if any(house.name(e).lower() == said for e in house.things(d))]:
        return called, []
    words = set(_words(name))
    if not words:
        return [], []
    found = [d for d in devices if words <= _hay(house, d)]
    return found, [] if found else [st for st in loose if words <= set(_words(f"{st.name} {st.entity_id.replace('_', ' ').replace('.', ' ')}"))]


class _Told:
    """One answer being put together: what an action takes is said once, however many things take it."""

    def __init__(self, house: _House, allowed: Callable[[str], bool], guarded: Callable[[HomeAssistant, str], bool]) -> None:
        self.house, self.allowed, self.guarded = house, allowed, guarded
        self.actions: dict[str, Any] = {}
        self.unshared = False

    async def thing(self, entity_id: str, name: str, ent: er.RegistryEntry | None, st: State | None) -> dict[str, Any]:
        out: dict[str, Any] = {"id": entity_id, "name": name}
        if kind := _kind(ent):
            out["part"] = kind
        if ent and ent.hidden_by:
            out["hidden"] = True
        if st is None:
            return out | {"state": "not loaded"}
        unit = st.attributes.get("unit_of_measurement")
        out["state"] = f"{st.state} {unit}" if unit and st.state not in ("unavailable", "unknown") else st.state
        if st.state == "unavailable":
            return out | {"state": "can't reach"}
        if more := reads(st):
            out["now"] = more
        for action, fields in (await accepts(self.house.hass, st, ent.platform if ent else None)).items():
            out.setdefault("can", []).append(action)
            general = self.actions.setdefault(action, {} if not fields else dict(fields))
            own = {k: v for k, v in fields.items() if general.setdefault(k, v) != v}  # its own choices, where two things differ
            if own:
                out.setdefault("its_own", {})[action] = own
        if "can" in out:
            if not self.allowed(entity_id):
                out["shared"], self.unshared = False, True
            if self.guarded(self.house.hass, entity_id):
                out["needs_yes"] = True
        return out

    async def device(self, dev: dr.DeviceEntry, everything: bool) -> dict[str, Any]:
        house, hass = self.house, self.house.hass
        out: dict[str, Any] = {"device": dev.name_by_user or dev.name or dev.id, "device_id": dev.id, "room": house.room(dev.area_id),
                               "maker": dev.manufacturer, "model": dev.model, "app": [e.title or e.domain for e in house.entries(dev)]}
        ents = sorted(house.things(dev), key=lambda e: (e.entity_category is not None, e.entity_id))
        off = [e for e in ents if e.disabled_by]
        on = [e for e in ents if not e.disabled_by]
        states = {e.entity_id: hass.states.get(e.entity_id) for e in on}
        if dev.disabled_by:
            out["switched_off"] = "the whole device is switched off in Home Assistant"
        if on and not everything and all(st is None or st.state == "unavailable" for st in states.values()):
            out |= {"cant_reach": True, "things": len(on)}  # wholly out of reach: a list of what can't be read helps nobody
        else:
            out["things"] = [await self.thing(e.entity_id, house.name(e), e, states[e.entity_id]) for e in on[:THINGS]]
            if len(on) > THINGS:
                out["more_things"] = len(on) - THINGS
        if off:  # there, but not loaded: an administrator can switch one on
            out["switched_off_parts"] = [{"id": e.entity_id, "name": house.name(e)} for e in off] if everything else [house.name(e) for e in off[:12]]
            if not everything and len(off) > 12:
                out["switched_off_parts"].append(f"... and {len(off) - 12} more")
        return {k: v for k, v in out.items() if v not in (None, [], "")}


def _brief(house: _House, dev: dr.DeviceEntry) -> dict[str, Any]:
    ents = [e for e in house.things(dev) if not e.disabled_by]
    states = [house.hass.states.get(e.entity_id) for e in ents]
    return {"device": dev.name_by_user or dev.name or dev.id, "room": house.room(dev.area_id), "things": len(ents),
            **({"cant_reach": True} if ents and all(s is None or s.state == "unavailable" for s in states) else {})}


WRONG = {ConfigEntryState.SETUP_RETRY: "it can't be reached and is being tried again", ConfigEntryState.SETUP_ERROR: "it couldn't start",
         ConfigEntryState.NOT_LOADED: "it isn't running", ConfigEntryState.MIGRATION_ERROR: "an update broke its settings"}


async def _app_names(hass: HomeAssistant) -> dict[str, tuple[str, list[ConfigEntry]]]:
    """What's connected to the house: {integration: (its own name, its entries)}."""
    found: dict[str, list[ConfigEntry]] = {}
    for entry in hass.config_entries.async_entries(include_ignore=False):
        if entry.domain != DOMAIN:
            found.setdefault(entry.domain, []).append(entry)
    out = {}
    for domain, entries in found.items():
        try:
            out[domain] = ((await async_get_integration(hass, domain)).name, entries)
        except IntegrationNotFound:
            out[domain] = (domain, entries)
    return out


def _app(house: _House, domain: str, name: str, entries: list[ConfigEntry]) -> dict[str, Any]:
    ids = {e.entry_id for e in entries}
    things = [e for e in house.ents.entities.values() if e.config_entry_id in ids and seen(e.entity_id)]
    reauth = {f["handler"] for f in house.hass.config_entries.flow.async_progress() if (f.get("context") or {}).get("source") == "reauth"}
    wrong = sorted({WRONG[e.state] for e in entries if e.state in WRONG and not e.disabled_by})
    titles = sorted({e.title for e in entries if e.title and e.title != name})
    return {"app": name, **({"called": titles[:12]} if titles else {}), "integration": domain,
            "devices": sum(1 for d in house.devices() if ids & _entry_ids(d)), "things": len(things),
            **({"wrong": wrong} if wrong else {}), **({"needs_sign_in": True} if domain in reauth else {}),
            **({"switched_off": True} if entries and all(e.disabled_by for e in entries) else {})}


async def describe(hass: HomeAssistant, name: str = "", room: str = "", app: str = "", everything: bool = False, *,
                   allowed: Callable[[str], bool], guarded: Callable[[HomeAssistant, str], bool]) -> dict[str, Any]:
    """A device or an app in full. With neither: every app connected to the house."""
    house = _House(hass)
    names = await _app_names(hass)
    out: dict[str, Any] = {}
    if not (name or room or app):
        rows = [_app(house, d, n, e) for d, (n, e) in names.items()]
        rows = [r for r in rows if r["things"] or r["devices"] or r.get("wrong") or r.get("needs_sign_in")]
        return {"apps": sorted(rows, key=lambda r: r["app"].lower()), "next": "give one's name for all it has"}
    if app:
        said = set(_words(app))
        called = lambda d, n, es: set(_words(f"{d.replace('_', ' ')} {n} " + " ".join(e.title or "" for e in es)))  # noqa: E731
        hits = [d for d, (n, _e) in names.items() if app.strip().lower() in (d, n.lower())] or [d for d, (n, es) in names.items() if said and said <= called(d, n, es)]
        if not hits:
            near = difflib.get_close_matches(app.lower(), [n.lower() for n, _ in names.values()], n=4, cutoff=0.5)
            return {"found": 0, "nearest": near, "next": "it isn't connected to this house under that name"}
        ids = {e.entry_id for d in hits for e in names[d][1]}
        out["apps"] = [_app(house, d, *names[d]) for d in hits]
        devices = [d for d in house.devices() if ids & _entry_ids(d)]
        loose: list[Any] = [st for e in house.ents.entities.values() if e.config_entry_id in ids and not e.device_id and seen(e.entity_id)
                            and (st := hass.states.get(e.entity_id))]  # fmt: skip
        if name:
            wanted = {d.id for d in find(house, name, room)[0]}
            devices, loose = [d for d in devices if d.id in wanted], []
    else:
        devices, loose = find(house, name, room)
    if not devices and not loose:
        if out:
            return out | {"found": 0, "next": "it's connected, and brought nothing that can be seen here"}
        called_by = sorted({d.name_by_user or d.name or "" for d in house.devices()} - {""})
        near = difflib.get_close_matches(name, called_by, n=5, cutoff=0.4) if name else []
        return {"found": 0, "nearest": near, "next": "nothing here goes by that name; the house's list has what there is"}
    if len(devices) > FULL:
        rows = [_brief(house, d) for d in devices]
        return out | {"found": len(devices), "devices": rows[:LISTED], "next": "name one (with its room) for all it has"}
    told = _Told(house, allowed, guarded)
    out["found"] = len(devices) + len(loose)
    if devices:
        out["devices"] = [await told.device(d, everything) for d in devices]
    if loose:
        out["things"] = [await told.thing(st.entity_id, st.name, house.ents.async_get(st.entity_id), st) for st in loose[:LISTED]]
    if told.actions:
        out["actions"] = told.actions  # a ? after a field: it can be left out
    if told.unshared:
        out["not_shared"] = ("shared: false means the household hasn't shared it with voice assistants: it can be read and not switched. "
                             "Only an administrator changes that.")
    return out


async def run(hass: HomeAssistant, a: dict[str, Any], *, allowed: Callable[[str], bool], guarded: Callable[[HomeAssistant, str], bool]) -> dict[str, Any]:
    given = {k: str(a.get(k) or "").strip() for k in ("name", "room", "app")}
    given["name"] = given["name"] or str(a.get("device") or "").strip()
    if len(" ".join(given.values())) > 300:
        raise HomeAssistantError("that name is too long to be a device's")
    return await describe(hass, **given, everything=bool(a.get("everything")), allowed=allowed, guarded=guarded)
