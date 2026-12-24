"""Combine enabled slot swaps and custom stat groups into one Simulator stat delta."""

import re

from itemswap import catalog, sets
from itemswap.contribution import STACKED, contribution, number, remove, replace, stack
from scouter import simulator

DUPLICATE_SLOTS = ("ring", "pendant", "totem")
# Totems are not on the scanned equipment grid, so they are swap-only slots the player fills in.
TOTEM_SLOTS = ("totem_1", "totem_2", "totem_3")
# Special skill ring type -> its Scouter input (`special` key).
RING_FIELDS = {
    "restraint": "restraintRing",
    "continuous": "continuosRing",
    "weapon": "weaponRing",
    "sum": "ringOfSum",
    "risk": "riskTaker",
}
RING_NAMES = {"restraint": "Ring of Restraint", "continuous": "Continuous Ring", "weapon": "Weapon Jump Ring",
              "sum": "Totalling Ring", "risk": "Risk Taker Ring"}
# The Continuous Ring is the passive special skill ring; the others are active. One of each works at a time.
PASSIVE_RINGS = {"continuous"}
# A Ring of Restraint and a Continuous Ring share one ring slot when either is Lv. 4 or higher. The one riding along
# is never scanned: it only shows in the Scouter inputs, and a swap sets it with the config's "paired" ring.
PAIRABLE = ("restraint", "continuous")
PAIR_LEVEL = 4


def swappable_slots(class_info=None):
    from utils.payload_data import read_payload_json

    layout = read_payload_json("src/flaming_data/equipment_layout.json")["slots"]
    fixed = catalog.unswappable(class_info)
    return [s for s in layout if s.split("_")[0] not in fixed] + list(TOTEM_SLOTS)


def blocked(class_info):
    if class_info.get("main") == "HP":
        return "Item swap does not support Demon Avenger: HP is the main stat and the Simulator has no HP field."
    return None


def validate_config(config, class_info=None):
    if not isinstance(config, dict) or not isinstance(config.get("slots", {}), dict):
        raise ValueError("Send the item swap as an object with slots and groups")
    if not isinstance(config.get("groups", []), list):
        raise ValueError("Custom stat groups must be a list")
    allowed = set(swappable_slots(class_info))
    for slot, entry in config.get("slots", {}).items():
        if slot not in allowed:
            raise ValueError(f"{slot} cannot be swapped")
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k, {}), dict) for k in ("current", "candidate")):
            raise ValueError(f"Invalid {slot} swap")
        if not all(_item_id((entry.get(k) or {}).get("item")) for k in ("current", "candidate")):
            raise ValueError(f"Invalid {slot} item")
    for group in config.get("groups", []):
        # Values carry their own sign. "mode" survives only in swaps saved before that change.
        if not isinstance(group, dict) or group.get("mode", "gain") not in ("gain", "lose"):
            raise ValueError("Invalid custom stat group")
        if not isinstance(group.get("name", ""), str) or len(group.get("name", "")) > 80:
            raise ValueError("Custom stat group names must be text up to 80 characters")
        if not isinstance(group.get("fields", {}), dict):
            raise ValueError("Invalid custom stat group")
    paired = config.get("paired")
    if paired is not None and (not isinstance(paired, dict) or not _item_id(paired.get("item"))):
        raise ValueError("Invalid paired ring")
    return config


def _item_id(item):
    """True for a valid item id: text, or none picked."""
    return item is None or isinstance(item, str)


def _add(total, part):
    for key, value in part.items():
        total[key] = stack(key, total.get(key, 0.0), value)


def _difference(candidate, current):
    return {k: replace(k, current.get(k, 0.0), candidate.get(k, 0.0)) for k in set(candidate) | set(current)}


def _signed_group(values, sign):
    """A negative IED or final damage value in a group is a source the player loses."""
    signed = {k: sign * v for k, v in values.items()}
    return {k: remove(k, -v) if k in STACKED and v < 0 else v for k, v in signed.items()}


def _clean(values):
    return {k: round(v, 6) for k, v in sorted(values.items()) if round(v, 6)}


def _unlisted_without_base(side):
    if side.get("item") != "custom" or not side.get("unlisted") or side.get("no_base"):
        return False
    return not any(number((side.get("custom_base") or {}).get(k), k) for k in (side.get("custom_base") or {}))


def _group_fields(group):
    allowed = {f["key"]: f for f in simulator.fields()}
    result = {}
    for key, value in group.get("fields", {}).items():
        if key not in allowed:
            raise ValueError(f"Unsupported simulator field: {key}")
        amount = number(value, allowed[key]["label"])
        f = allowed[key]
        if not f["min"] <= amount <= f["max"]:
            raise ValueError(f"{group.get('name') or 'Custom group'}: {f['label']} must be between "
                             f"{f['min']} and {f['max']}")
        if amount:
            result[key] = amount
    return result


def _set_hint(slots):
    """Pieces before and after the enabled swaps for sets whose effects are not counted automatically."""
    items = catalog.by_id()
    tracked = {entry.get("catalog_label") for entry in sets.table()["sets"]}
    counts = {}
    for entry in slots.values():
        before = items.get((entry.get("current") or {}).get("item"))
        after = items.get((entry.get("candidate") or {}).get("item")) if entry.get("enabled") else before
        for record, index in ((before, 0), (after, 1)):
            if record and record.get("set_label") and record["set_label"] not in tracked:
                counts.setdefault(record["set_label"], [0, 0])[index] += 1
    return [{"set": label, "before": b, "after": a} for label, (b, a) in sorted(counts.items()) if b != a]


def _record(side):
    item = (side or {}).get("item")
    return catalog.by_id().get(item) if item and item != "custom" else None


def _ring_type(side):
    record = _record(side)
    if record is None and (side or {}).get("scanned_name"):
        key = catalog.normalize(side["scanned_name"])
        record = next((r for r in catalog.database()["items"] if r.get("special_ring")
                       and key in {catalog.normalize(n) for n in [r["name"], *r["aliases"]]}), None)
    return (record or {}).get("special_ring")


def _ring_level(value):
    try:
        level = int(float(value or 0))
    except (TypeError, ValueError):
        return 0
    return level if 0 <= level <= 6 else 0


def rings(slots, before, paired=None):
    """Special skill ring levels after the enabled swaps, as the Scouter inputs that change.

    `before` is {ring type: level} from the saved Scouter inputs; the baseline already includes those skills.
    A candidate seed ring with no level picked has the player's own level for that ring, when they have one.
    `paired` is the Ring of Restraint or Continuous Ring worn in the same slot as the other one (no slot of its own).
    """
    before = {kind: _ring_level(before.get(kind)) for kind in RING_FIELDS}
    after, problems = dict(before), []
    ring_slots = {slot: entry for slot, entry in slots.items() if slot.split("_")[0] == "ring"}

    def swapped(entry):
        return entry.get("enabled") and (entry.get("candidate") or {}).get("item")

    def kinds(side_of):
        return {(_ring_type(side_of(e)) or {}).get("type") for e in ring_slots.values()} & set(PAIRABLE)

    for entry in ring_slots.values():
        ring = _ring_type(entry.get("current")) if swapped(entry) else None
        if ring:
            after[ring["type"]] = 0
    # The special skill rings in ring slots after the swap: {ring type: [(slot, skill level, swapped in)]}.
    worn = {}
    for slot, entry in sorted(ring_slots.items()):
        side = entry.get("candidate") if swapped(entry) else entry.get("current")
        ring = _ring_type(side)
        if not ring:
            continue
        if not swapped(entry):
            level = before[ring["type"]]
        else:
            level = ring["level"] or _ring_level((side or {}).get("ring_level")) or before[ring["type"]]
            if not level:
                problems.append(f"{slot}: pick the skill level of the candidate {RING_NAMES[ring['type']]}.")
        worn.setdefault(ring["type"], []).append((slot, level, bool(swapped(entry))))
    # Only one ring of each special skill can be worn. Two read from the scan are left alone (the baseline is what
    # was scanned); a swap that puts a second one on is refused.
    for kind, rows in worn.items():
        if len(rows) > 1 and any(added for _, _, added in rows):
            problems.append(f"Only one {RING_NAMES[kind]} can be worn, but {' and '.join(s for s, _, _ in rows)} "
                            "would each hold one. Turn off one of those swaps.")
    # A ring type in a slot has that ring's level: the one swapped in, never the higher of it and the ring it
    # replaces (or the player's own paired ring of that type, which it displaces: two of one type are never worn).
    for kind, rows in worn.items():
        level = next((lvl for _, lvl, added in rows if added), rows[0][1])
        if level:
            after[kind] = level
    hosts_before = kinds(lambda e: e.get("current"))
    hosts_after = set(worn) & set(PAIRABLE)
    # The player's own paired ring rides on the host ring: once no Restraint or Continuous Ring is left in a slot,
    # it has nowhere to go.
    if hosts_before and not hosts_after:
        for kind in PAIRABLE:
            if kind not in hosts_before:
                after[kind] = 0
    # A Restraint or Continuous Ring swapped for the other type in its own slot is not lost: it becomes the paired
    # ring of its replacement (in place of the player's own paired ring), unless another paired ring is picked.
    if not (paired and paired.get("item")):
        for entry in ring_slots.values():
            if not swapped(entry):
                continue
            old = (_ring_type(entry.get("current")) or {}).get("type")
            new = (_ring_type(entry.get("candidate")) or {}).get("type")
            if old in PAIRABLE and new in PAIRABLE and old != new and old not in hosts_after:
                after[old] = before[old]
    if paired and paired.get("item"):
        ring = _ring_type(paired)
        kind = (ring or {}).get("type")
        level = (ring or {}).get("level") or _ring_level(paired.get("ring_level")) or before.get(kind, 0)
        if kind not in PAIRABLE:
            problems.append("The paired ring must be a Ring of Restraint or a Continuous Ring.")
        elif not hosts_after:
            problems.append(f"The paired {RING_NAMES[kind]} rides along with a Ring of Restraint or Continuous Ring "
                            "in a ring slot, and none is left after this swap.")
        elif kind in hosts_after:
            other = RING_NAMES[PAIRABLE[1 - PAIRABLE.index(kind)]]
            problems.append(f"A {RING_NAMES[kind]} is already in a ring slot; the paired ring must be a {other}.")
        elif not level:
            problems.append(f"Pick the skill level of the paired {RING_NAMES[kind]}.")
        else:
            # Renting one replaces the player's own paired ring, so its level is the rental's, not the higher one.
            after[kind] = level
    changes = [{"type": kind, "ring": RING_NAMES[kind], "before": before[kind], "after": after[kind]}
               for kind in RING_FIELDS if before[kind] != after[kind]]
    settings = {f"special.{RING_FIELDS[c['type']]}": str(c["after"]) for c in changes}
    warnings = []
    active = [RING_NAMES[k] for k in RING_FIELDS if k not in PASSIVE_RINGS and after[k]]
    # Only warn when a swap adds an active ring skill; levels already in the saved inputs are the player's own.
    added = any(c["type"] not in PASSIVE_RINGS and c["after"] and not c["before"] for c in changes)
    if added and len(active) > 1:
        warnings.append(f"Only one active special skill ring works at a time, but {', '.join(active)} are all "
                        "counted. Turn off the swaps you would not use together.")
    pair = [after[k] for k in PAIRABLE]
    # Worn in ring slots of their own, the two need no level; only a pair sharing one slot does.
    paired_up = len(hosts_after) < len(PAIRABLE)
    if all(pair) and paired_up and max(pair) < PAIR_LEVEL and any(before[k] != after[k] for k in PAIRABLE):
        warnings.append("A Ring of Restraint and a Continuous Ring are only worn together when one of them is "
                        f"Lv. {PAIR_LEVEL} or higher.")
    return {"changes": changes, "settings": settings, "warnings": warnings, "blockers": problems}


FORCE_LABELS = {"arcane": "Arcane Power", "sacred": "Sacred Power"}


def _force(side):
    if (side or {}).get("item") == "custom":
        typed = side.get("custom_force") or {}
        values = {key: number(typed.get(key), f"Totem {label}") for key, label in FORCE_LABELS.items()}
        if any(v < 0 or v != int(v) for v in values.values()):
            raise ValueError("Totem Arcane and Sacred Power must be whole numbers of 0 or more")
        return values
    return (_record(side) or {}).get("force") or {}


def force(slots):
    """Arcane and Sacred Power gained from the enabled swaps (totems), for the boss estimates."""
    result = {}
    for entry in slots.values():
        if not entry.get("enabled"):
            continue
        current, candidate = _force(entry.get("current")), _force(entry.get("candidate"))
        for key in FORCE_LABELS:
            change = candidate.get(key, 0) - current.get(key, 0)
            if change:
                result[key] = int(result.get(key, 0) + change)
    return result


def force_settings(user, force):
    """Arcane and Sacred Force after the swap, as Scouter inputs: the saved value plus the change, never below 0."""
    settings = {}
    for key, field in (("arcane", "arcaneForce"), ("sacred", "authenticForce")):
        if force.get(key):
            saved = float((user.get("stat") or {}).get(field) or 0)
            settings[f"stat.{field}"] = str(max(0, int(saved + force[key])))
    return settings


def scenario(user, computed):
    """The Scouter inputs a swap changes (ring skill levels, Arcane/Sacred Force), as Simulator settings."""
    return {**computed["ring_settings"], **force_settings(user, computed["force"])}


SETTING_LABELS = {**{f"special.{field}": f"{RING_NAMES[kind]} level" for kind, field in RING_FIELDS.items()},
                  "stat.arcaneForce": "Arcane Force", "stat.authenticForce": "Sacred Force"}


def scenario_blockers(user, computed):
    """The Simulator refuses a setting the baseline calculation's inputs do not have; say so before Simulate."""
    from scouter.simulator import settings_of

    allowed = settings_of(user)
    missing = [SETTING_LABELS.get(p, p) for p in sorted(scenario(user, computed)) if p not in allowed]
    if not missing:
        return []
    return [f"This calculation was saved without {', '.join(missing)}, which this swap changes. Calculate again, "
            "then pick the new result as the baseline."]


SET_WORDS = re.compile(r"\bsets?\b", re.IGNORECASE)


# First words of set labels that also name other things (Guild skills, Dawn Warrior, a superior potential...): those
# sets are only recognized by their full name.
AMBIGUOUS_FIRST_WORDS = {"boss", "red", "root", "arcane", "guild", "dawn", "superior", "reinforced"}


def _group_warnings(groups):
    labels = [entry["label"].casefold() for entry in sets.table()["sets"]]
    # "Pitched 3 -> 2" names a set by its first word.
    labels += [label.split()[0] for label in labels if label.split()[0] not in AMBIGUOUS_FIRST_WORDS]
    # Whole words only, so a label never matches inside a longer word.
    alternatives = "|".join(re.escape(label) for label in sorted(set(labels), key=len, reverse=True))
    pattern = re.compile(f"(?<![A-Za-z0-9_])(?:{alternatives})(?![A-Za-z0-9_])", re.IGNORECASE)
    names = [g.get("name") or "" for g in groups if g.get("enabled")]
    flagged = [n for n in names if SET_WORDS.search(n) or pattern.search(n)]
    return [f"Set effects are now counted automatically. Check that the custom group “{name}” does not count "
            "a set effect twice." for name in flagged]


TOTEM_WARNING = ("Totems are not scanned, and your stats already include the totems you wear. No current totem is "
                 "set, so the candidate totems count in full; if you wear totems, pick them as the current totems.")


def _number_or_zero(value):
    try:
        return number(value, "")
    except ValueError:
        return 0


def _totem_warnings(slots):
    """A totem candidate over an empty slot is a pure gain; only right when the player wears no totems at all."""
    def worn(side):
        side = side or {}
        if side.get("item") != "custom":
            return bool(side.get("item"))
        # A custom totem with nothing typed is no totem, as the editor shows it.
        typed = [*(side.get("custom_base") or {}).values(), *(side.get("custom_force") or {}).values()]
        return any(_number_or_zero(v) for v in typed)

    totems = [slots[s] for s in TOTEM_SLOTS if s in slots]
    if any(worn(e.get("current")) for e in totems):
        return []
    adding = any(e.get("enabled") and (e.get("candidate") or {}).get("item") for e in totems)
    return [TOTEM_WARNING] if adding else []


def _duplicates(slots):
    seen, warnings = {}, []
    names = catalog.by_id()
    for slot, entry in sorted(slots.items()):
        part = slot.split("_")[0]
        if part not in DUPLICATE_SLOTS:
            continue
        side = entry.get("candidate") if entry.get("enabled") else entry.get("current")
        item = (side or {}).get("item")
        if item and item != "custom" and not _ring_type(side):
            if (part, item) in seen:
                warnings.append(f"{names[item]['name']} is in both {seen[(part, item)]} and {slot}. "
                                "Check that the game allows wearing two.")
            seen[(part, item)] = slot
    return warnings


def compute(class_info, config, context=None):
    """Per-slot and per-group deltas, the combined `changes`, blockers and warnings. Never calls Scouter.

    `context` comes from the saved character: `fixed` (names of unswappable items such as the weapon, for set
    counts), `interactive` (Interactive world: rental bonus potential) and `rings` ({ring type: skill level})."""
    context = context or {}
    validate_config(config, class_info)
    class_info = {**class_info, "interactive": bool(context.get("interactive"))}
    result = {"slots": {}, "groups": [], "group_total": {}, "delta": {}, "changes": {}, "blockers": [],
              "warnings": [], "errors": {}, "set_hint": [], "sets": [], "set_total": {}, "rings": [],
              "ring_settings": {}, "force": {}}
    reason = blocked(class_info)
    if reason:
        result["blockers"].append(reason)
        return result
    slots = config.get("slots", {})
    total = {}
    for slot, entry in sorted(slots.items()):
        current_parts, candidate_parts = {}, {}
        try:
            current = contribution(class_info, slot, entry.get("current") or {}, current_parts)
            candidate = contribution(class_info, slot, entry.get("candidate") or {}, candidate_parts) if (
                entry.get("candidate") or {}).get("item") else None
        except ValueError as exc:
            result["errors"][slot] = str(exc)
            if entry.get("enabled"):
                result["blockers"].append(f"{slot}: {exc}")
            continue
        delta = _difference(candidate, current) if candidate is not None else {}
        result["slots"][slot] = {"enabled": bool(entry.get("enabled")), "current": current,
                                 "candidate": candidate, "delta": _clean(delta),
                                 "parts": {"current": current_parts, "candidate": candidate_parts or None}}
        if not entry.get("enabled"):
            continue
        if candidate is None:
            result["blockers"].append(f"Choose a candidate item for {slot}, or turn its swap off.")
        if _unlisted_without_base(entry.get("current") or {}):
            result["blockers"].append(
                f"Your current {slot} is not in the item list. Enter its base stats or tick "
                "“Continue without base stats”; otherwise the new item's whole base counts as a gain."
            )
        _add(total, delta)
    group_total = {}
    for group in config.get("groups", []):
        sign = -1 if group.get("mode") == "lose" else 1
        try:
            values = _group_fields(group)
        except ValueError as exc:
            result["errors"][f"group:{group.get('id')}"] = str(exc)
            if group.get("enabled"):
                result["blockers"].append(str(exc))
            continue
        signed = _clean(_signed_group(values, sign))
        result["groups"].append({"id": group.get("id"), "name": group.get("name", ""),
                                 "enabled": bool(group.get("enabled")), "delta": signed})
        if group.get("enabled"):
            _add(group_total, signed)
            _add(total, signed)
    result["group_total"] = _clean(group_total)
    result["sets"] = sets.effects(class_info, slots, context.get("fixed") or ())
    result["set_total"] = sets.total(result["sets"])
    _add(total, result["set_total"])
    ring = rings(slots, context.get("rings") or {}, config.get("paired"))
    result["rings"], result["ring_settings"] = ring["changes"], ring["settings"]
    result["blockers"].extend(ring["blockers"])
    try:
        result["force"] = force(slots)
    except ValueError as exc:
        result["blockers"].append(str(exc))
    result["delta"] = _clean(total)
    ied = {f["key"]: f for f in simulator.fields()}["ignoreGuard"]
    if result["delta"].get("ignoreGuard", 0) < ied["min"]:
        result["blockers"].append(
            f"These swaps remove more IED than the Simulator can express: they need "
            f"{result['delta']['ignoreGuard']:.2f}% Additional IED and the field goes down to {ied['min']}%."
        )
    else:
        try:
            result["changes"] = simulator.validate(result["delta"])
        except ValueError as exc:
            result["blockers"].append(f"Combined change: {exc}")
    if (not any(e.get("enabled") for e in slots.values()) and not any(g.get("enabled") for g in config.get("groups", []))
            and not (config.get("paired") or {}).get("item")):
        result["blockers"].append("Turn on at least one slot swap or custom stat group.")
    result["warnings"] = (_duplicates(slots) + ring["warnings"] + _group_warnings(config.get("groups", []))
                          + _totem_warnings(slots))
    result["set_hint"] = _set_hint(slots)
    return result


def enabled_slots(config):
    return sorted(slot for slot, entry in config.get("slots", {}).items() if entry.get("enabled"))
