"""Anything in the room that Home Assistant can work, not only what Sterling has a tool of its own for.

room_control is one general tool: read a device's state and the controls it has, then use any of them. What keeps it
safe is here, and an upgrade that nobody tapped can't change this file (deploy/upgrader.py):
- Only things in Sterling's own area. The house has other people's speakers and TVs in Home Assistant too, so another
  device's name anywhere in a call is refused, not just as its target.
- Only the kinds in KINDS. No locks, alarms, garage doors, or Home Assistant's own running.
- Nothing warmer than the heating limit, whichever control it comes through: that's set_heating, which asks George.
"""
from __future__ import annotations

import re

KINDS = {"light", "switch", "media_player", "climate", "number", "select", "button", "fan", "cover", "humidifier", "remote",
         "scene", "vacuum", "input_boolean", "input_number", "input_select", "input_button"}
LOOK_ONLY = {"sensor", "binary_sensor"}
DOORS = {"garage", "door", "gate"}   # covers that let people in
# play_music does these properly; a preset can hide any temperature.
NOT_HERE = {"media_player.play_media": "use play_music", "climate.set_preset_mode": "presets can go past the heating limit"}
ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
TARGETS = {"entity_id", "device_id", "area_id", "label_id", "floor_id"}
DULL = {"entity_picture", "entity_picture_local", "icon", "supported_features", "attribution", "access_token", "token", "friendly_name"}
VALUE_MAX = 200


def values(data):
    """Every single value in a call, however deep."""
    if isinstance(data, dict):
        for v in data.values():
            yield from values(v)
    elif isinstance(data, (list, tuple)):
        for v in data:
            yield from values(v)
    else:
        yield data


def refuse(entity: str, service: str, data: dict, states: dict, heating_max: float) -> str:
    """Why this call can't be made, or "" if it can. states: the area's own, by entity."""
    if entity not in states:
        return f"there's no {entity} in this room"
    kind = entity.split(".", 1)[0]
    if kind in LOOK_ONLY:
        return "that can only be read"
    if kind not in KINDS:
        return f"a {kind} isn't something I'm allowed to work"
    if "." in service and service.split(".", 1)[0] != kind:
        return f"{service} isn't one of that device's controls"
    name = service.split(".")[-1]
    if not re.fullmatch(r"[a-z_]+", name):
        return "that isn't a control"
    if why := NOT_HERE.get(f"{kind}.{name}"):
        return why
    attrs = states[entity].get("attributes") or {}
    if kind == "cover" and attrs.get("device_class") in DOORS:
        return "I don't open doors or gates"
    if TARGETS & set(data):
        return "name the device with entity, one at a time"
    for v in values(data):
        if isinstance(v, str) and ENTITY.fullmatch(v) and v not in states:
            return f"{v} isn't in this room"
    degrees = kind == "climate" or "°" in str(attrs.get("unit_of_measurement") or "")
    if degrees:
        for v in values(data):
            try:
                hot = not isinstance(v, bool) and float(v) > heating_max
            except (TypeError, ValueError):
                continue
            if hot:
                return f"that's above the {heating_max:g}° limit; set_heating asks George"
    return ""


def listing(states: dict) -> str:
    lines = []
    for e, s in sorted(states.items()):
        kind = e.split(".", 1)[0]
        if kind in KINDS | LOOK_ONLY:
            unit = (s.get("attributes") or {}).get("unit_of_measurement") or ""
            lines.append(f"- {e} ({(s.get('attributes') or {}).get('friendly_name') or e}): {str(s.get('state'))[:VALUE_MAX]}{unit}"
                         + (" [read only]" if kind in LOOK_ONLY else ""))
    return "\n".join(lines) or "Nothing."


def detail(entity: str, state: dict, services: dict) -> str:
    """One device: how it is now, and each control with what it takes."""
    attrs = {k: v for k, v in (state.get("attributes") or {}).items() if k not in DULL}
    lines = [f"{entity}: {str(state.get('state'))[:VALUE_MAX]}"] + [f"  {k}: {str(v)[:VALUE_MAX]}" for k, v in attrs.items()]
    kind = entity.split(".", 1)[0]
    if kind not in KINDS:
        return "\n".join(lines + ["It can only be read."])
    lines.append("Controls:")
    for name, s in sorted(services.items()):
        if f"{kind}.{name}" in NOT_HERE:
            continue
        fields = {}
        for k, f in ((s or {}).get("fields") or {}).items():
            fields |= {k: f} if "fields" not in (f or {}) else f["fields"]   # Home Assistant groups the advanced ones
        lines.append(f"- {name}" + (f" ({', '.join(fields)})" if fields else "")
                     + (f": {str(s['description'])[:120]}" if (s or {}).get("description") else ""))
    return "\n".join(lines)
