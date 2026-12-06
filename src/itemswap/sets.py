"""Set effects gained or lost by an item swap, counted from every equipped piece.

The baseline stats come from the Character Info screen, so they already include the current set effects.
Only the difference between the set effects after the swap and before it is sent to the Simulator.
"""

from functools import lru_cache

from itemswap import catalog
from itemswap.contribution import STATS, _add, _add_stats, replace, stack
from utils.payload_data import read_payload_json

PATH = "src/itemswap/data/set_effects.json"
TIER_KEYS = {"allStat", "att", "bossDmg", "ignoreGuard", "criDmg", "job_stats"}
KINDS = {"boss", "armor", "gollux", "rental", "totem"}
# A lucky item counts toward an armor set only once that set has this many real pieces.
LUCKY_MINIMUM = 3
# Armor set name prefixes ("Eternal ", "AbsoLab ") only name set pieces in these slots: Eternal Time Emblem and the
# AbsoLab/Arcane Umbra kataras (secondaries) share the prefix but are not set members.
PREFIX_PARTS = {"hat", "top", "bottom", "shoulder", "cape", "gloves", "shoes"}


def validate(data):
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("sets"), list):
        raise ValueError("Invalid set effect table")
    ids = set()
    for entry in data["sets"]:
        where = f"Set effect {entry.get('id')!r}"
        if entry.get("id") in ids or entry.get("kind") not in KINDS or not entry.get("label"):
            raise ValueError(f"{where} is invalid")
        ids.add(entry["id"])
        if not entry.get("tiers") or not all(key.isdigit() and int(key) >= 2 for key in entry["tiers"]):
            raise ValueError(f"{where} needs tiers of 2 or more pieces")
        for tier in entry["tiers"].values():
            if not set(tier) <= TIER_KEYS:
                raise ValueError(f"{where} has unknown tier stats {sorted(set(tier) - TIER_KEYS)}")
    return data


@lru_cache(maxsize=1)
def table():
    return validate(read_payload_json(PATH))


def _starts(name, prefixes):
    folded = str(name or "").casefold()
    return any(folded.startswith(p.casefold()) for p in prefixes)


@lru_cache(maxsize=1)
def _member_names():
    return {entry["id"]: {catalog.normalize(n) for n in entry.get("members", [])} for entry in table()["sets"]}


def sets_of(names, label=None, weapon=False, part=None):
    """Ids of the sets an item belongs to, from its catalog set label or any of its names.

    `part` is the item's slot ("hat", "emblem"...): set prefixes only count in armor slots, or for the weapon. With no
    part (a name alone) they count anywhere."""
    found = []
    prefixed = weapon or part is None or part in PREFIX_PARTS
    for entry in table()["sets"]:
        if label is not None:
            hit = label == entry.get("catalog_label")
        else:
            keys = {catalog.normalize(n) for n in names if n}
            hit = bool(keys & _member_names()[entry["id"]]) or any(
                (prefixed and _starts(n, entry.get("prefixes", [])))
                or (weapon and _starts(n, entry.get("weapon_prefixes", [])))
                for n in names
            )
        if hit:
            found.append(entry["id"])
    return found


def is_lucky_weapon(name):
    return _starts(name, table()["lucky_weapon_prefixes"])


@lru_cache(maxsize=1)
def _jobs_by_name():
    """Normalized item name -> its job group, for names that belong to one job only."""
    jobs = {}
    for record in catalog.database()["items"]:
        for name in (record["name"], *record["aliases"]):
            jobs.setdefault(catalog.normalize(name), set()).add(record.get("job"))
    return {name: next(iter(found)) for name, found in jobs.items() if len(found) == 1}


def _piece(side, slot=None):
    """(identity, set ids, lucky, job) for one swap side in `slot`, or None for an empty slot. The job is the
    item's job group (for a scanned item, that of the listed item with its name, if any), so a set's job stats can
    follow the piece."""
    item = (side or {}).get("item")
    if not item:
        return None
    record = catalog.by_id().get(item) if item != "custom" else None
    if record:
        label = record.get("set_label")
        ids = sets_of([], label) if label else sets_of([record["name"], *record["aliases"]], part=record["slot"])
        return record["id"], ids, bool(side.get("lucky")), record.get("job")
    name = side.get("scanned_name")
    if not name:
        return None
    part = slot.split("_")[0] if slot else None
    key = catalog.normalize(name)
    return key, sets_of([name], part=part), bool(side.get("lucky")), _jobs_by_name().get(key)


def count(pieces):
    """Pieces per set, including a lucky item for armor sets with enough real pieces."""
    real, lucky = {}, False
    for piece in pieces:
        if piece is None:
            continue
        identity, ids, piece_lucky, _ = piece
        lucky = lucky or piece_lucky
        for set_id in ids:
            real.setdefault(set_id, set()).add(identity)
    totals = {set_id: len(items) for set_id, items in real.items()}
    if lucky:
        lucky_ids = {p[0] for p in pieces if p and p[2]}
        for entry in table()["sets"]:
            have = real.get(entry["id"], set())
            # A lucky item that is a real member of the set already counts once.
            if entry["kind"] == "armor" and len(have) >= LUCKY_MINIMUM and not lucky_ids <= have:
                totals[entry["id"]] = len(have) + 1
    return totals


def bonus(entry, pieces, class_info, job=None):
    """Simulator fields granted by `pieces` of one set: every tier up to that count."""
    result = {}
    if job is None:
        jobs, _ = catalog.class_key(class_info)
        job = jobs[0] if jobs else None
    for threshold, tier in sorted(entry["tiers"].items(), key=lambda kv: int(kv[0])):
        if pieces < int(threshold):
            break
        flat = dict.fromkeys(STATS, tier.get("allStat", 0))
        for stat, value in (tier.get("job_stats", {}).get(job) or {}).items():
            flat[stat] = flat.get(stat, 0) + value
        flat["att"] = flat["matt"] = tier.get("att", 0)
        _add_stats(result, flat, class_info)
        for key in ("bossDmg", "criDmg", "ignoreGuard"):
            _add(result, key, tier.get(key, 0))
    return _clean(result)


def _clean(values):
    return {k: round(v, 6) for k, v in sorted(values.items()) if round(v, 6)}


def effects(class_info, slots, fixed=()):
    """Set pieces before and after the enabled swaps, and the stat change for each set that changes.

    `fixed` holds the names of items that cannot be swapped (the weapon); they count on both sides."""
    before, after = [], []
    for name in fixed:
        if name:
            weapon = sets_of([name], weapon=True)
            piece = (catalog.normalize(name), weapon, is_lucky_weapon(name), None)
            before.append(piece)
            after.append(piece)
    for slot, entry in slots.items():
        current = _piece(entry.get("current"), slot)
        candidate = _piece(entry.get("candidate"), slot) if entry.get("enabled") else current
        before.append(current)
        after.append(candidate)
    old, new = count(before), count(after)
    jobs = {set_id: next((p[3] for p in before + after if p and p[3] and set_id in p[1]), None)
            for set_id in set(old) | set(new)}
    rows = []
    for entry in table()["sets"]:
        a, b = old.get(entry["id"], 0), new.get(entry["id"], 0)
        if a == b:
            continue
        job = jobs.get(entry["id"])
        start, end = bonus(entry, a, class_info, job), bonus(entry, b, class_info, job)
        delta = _clean({k: replace(k, start.get(k, 0.0), end.get(k, 0.0)) for k in set(start) | set(end)})
        rows.append({"set": entry["label"], "id": entry["id"], "before": a, "after": b, "delta": delta})
    return rows


def total(rows):
    result = {}
    for row in rows:
        for key, value in row["delta"].items():
            result[key] = stack(key, result.get(key, 0.0), value)
    return _clean(result)
