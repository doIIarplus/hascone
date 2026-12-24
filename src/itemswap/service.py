"""Item swap tab data: catalog with scan prefill, and the no-network preview."""

from itemswap import catalog, prefill, sets, swap
from itemswap.contribution import resolve, uses_magic
from utils.payload_data import ROOT

TOTEM_NOTE = ("Totems are not scanned. Pick the totem you wear here now, or Custom totem to type in its stats; "
              "leave it empty if the slot is empty. Your scanned stats already include your real totems.")
# The rent dialog's target for the ring that rides along in the same slot (config "paired", not a slot).
PAIRED = "paired"
ICONS = "web/items/rental"
NO_INPUTS = ("This calculation was saved without its inputs, so it cannot be simulated. Calculate again, then pick "
             "the new result as the baseline.")
# Rental pieces in the order the prefill panel lists them.
RENTAL_ORDER = ("face", "eye", "earring", "pendant", "belt", "ring", "totem")


def _gear(identifier):
    from flaming import characters

    try:
        return characters.load(identifier)
    except (OSError, ValueError, KeyError):
        return {}


def weapon_name(gear):
    return ((gear.get("equipment") or {}).get("weapon") or {}).get("name")


def context(gear, user, record=None):
    """What the swap needs besides its own config: the weapon (sets), world type and ring skill levels.

    The weapon is the one saved with `record`, the baseline calculation, so set counts match its stats.
    Calculations saved before weapons were kept use the latest scanned weapon (`weapon_saved` is False)."""
    saved = record is not None and "weapon" in record
    weapon = record["weapon"] if saved else weapon_name(gear)
    special = (user or {}).get("special") or {}
    return {
        "fixed": [weapon] if weapon else [],
        "weapon_saved": saved,
        "interactive": special.get("isReboot") is False,
        "rings": {kind: special.get(key) for kind, key in swap.RING_FIELDS.items()},
    }


RENTAL_RINGS = {"restraint": "finite-red-beryl-ring", "continuous": "infinite-red-beryl-ring"}


def rental_targets(current, alone=False):
    """Default slot for each rental piece: the slot it most likely replaces, never a guess between two set pieces
    when a slot outside any tracked set is free. With `alone`, a rental ring's slot when the other one is not rented."""
    def in_set(slot):
        piece = sets._piece(current.get(slot), slot)
        return piece[1] if piece else []

    counts = sets.count([sets._piece(side, slot) for slot, side in current.items()])

    def weight(slot):
        return min((counts.get(set_id, 0) for set_id in in_set(slot)), default=0)

    def filled(slot):
        # Any item counts, a typed-in custom one with no scanned name too.
        return bool((current.get(slot) or {}).get("item"))

    # An empty slot costs nothing, so it always wins; then a slot outside any set, then the smallest set.
    pendants = [s for s in ("pendant_1", "pendant_2") if s in current]
    pendant = (min(pendants, key=lambda s: (filled(s), bool(in_set(s)), weight(s), -pendants.index(s)))
               if pendants else None)
    ring_slots = [s for s in current if s.startswith("ring_")]
    # A rental ring replaces the Ring of Restraint or Continuous Ring of its own type when you wear one. Otherwise it
    # rides along as the paired ring of the one you do wear (you may own only one of the two). With neither worn, the
    # two share the ring that costs the least (an empty slot, then no other special ring, then no set, then the smallest
    # set): the Finite ring goes in it and the Infinite ring is paired; rented alone, either one goes in it.
    worn = {}
    for slot in ring_slots:
        kind = (swap._ring_type(current.get(slot)) or {}).get("type")
        if kind in swap.PAIRABLE:
            worn.setdefault(kind, slot)
    if worn:
        rings = {RENTAL_RINGS[kind]: worn.get(kind, PAIRED) for kind in swap.PAIRABLE}
    else:
        rest = sorted(ring_slots, key=lambda s: (filled(s), bool(swap._ring_type(current.get(s))), bool(in_set(s)),
                                                 weight(s), -ring_slots.index(s)))
        free = rest[0] if rest else None
        rings = {RENTAL_RINGS["restraint"]: free, RENTAL_RINGS["continuous"]: free if alone else PAIRED}
    targets = {}
    for record in catalog.database()["items"]:
        if "rental" not in record:
            continue
        part = record["slot"]
        if part == "pendant":
            targets[record["id"]] = pendant
        elif part == "ring":
            targets[record["id"]] = rings.get(record["id"])
        elif part == "totem":
            used = set(targets.values())
            targets[record["id"]] = next((s for s in swap.TOTEM_SLOTS if s not in used), None)
        else:
            targets[record["id"]] = next((s for s in current if s.split("_")[0] == part), None)
    return targets


def rentals(current):
    targets, alone = rental_targets(current), rental_targets(current, alone=True)
    pieces = [r for r in catalog.database()["items"] if "rental" in r]
    pieces.sort(key=lambda r: (RENTAL_ORDER.index(r["slot"]), r["name"]))
    def icon(item_id):
        return f"/static/items/rental/{item_id}.png" if (ROOT / ICONS / f"{item_id}.png").exists() else None

    # "alone": a rental ring's slot when the other rental ring is not rented with it.
    return [{"id": r["id"], "name": r["name"], "slot": r["slot"], "target": targets.get(r["id"]), "icon": icon(r["id"]),
             **({"alone": alone.get(r["id"])} if r["slot"] == "ring" else {})} for r in pieces]


def rentals_for(config):
    """The rent dialog's pieces with default slots for the gear as it is on screen: each slot's current item in
    `config`, edits included. Slots missing from `config` count as empty."""
    swap.validate_config(config)
    current = {slot: (config.get("slots", {}).get(slot) or {}).get("current") or {"item": None}
               for slot in swap.swappable_slots()}
    return rentals(current)


def catalog_payload(identifier):
    from scouter import profiles
    from utils.payload_data import read_payload_json

    data = profiles.load(identifier)
    info = data["class_info"]
    gear = _gear(identifier)
    equipment = gear.get("equipment") or {}
    current, notes = {}, {}
    slots = swap.swappable_slots(info)
    for slot in slots:
        if slot in swap.TOTEM_SLOTS:
            current[slot], notes[slot] = {"item": None}, [TOTEM_NOTE]
            continue
        current[slot], notes[slot] = prefill.side(slot, equipment.get(slot), info)
    items = []
    for item in catalog.for_class(info):
        # The editor's Stars box needs the cap the server enforces (level-based unless listed).
        _, _, _, cap, _ = resolve({"item": item["id"]}, item["slot"])
        items.append({**item, "star_cap": cap})
    ctx = context(gear, profiles.effective(data))
    return {
        "items": items,
        "layout": read_payload_json("src/flaming_data/equipment_layout.json")["slots"],
        # Only what the slot grid needs to show icons; the gear itself stays on the gear endpoint.
        "equipment": {k: {"name": v.get("name"), "occupied": v.get("occupied"), "updated": v.get("updated")}
                      for k, v in equipment.items()},
        "captured": gear.get("equipment_captured"),
        "slots": slots,
        "totems": list(swap.TOTEM_SLOTS),
        "unswappable": sorted(catalog.unswappable(info)),
        "current": current,
        "notes": notes,
        "rentals": rentals(current),
        # Special skill ring type of each scanned ring, matched as the swap matches it (names and aliases).
        "ring_types": {slot: ring["type"] for slot, side in current.items() if slot.startswith("ring_")
                       and (ring := swap._ring_type(side))},
        "interactive": ctx["interactive"],
        "weapon": (ctx["fixed"] or [None])[0],
        "blocked": swap.blocked(info),
        "class": {"main": info["main"], "sub": info["sub"], "sub2": info["sub2"], "magic": uses_magic(info),
                  "xenon": info.get("slug") == "xenon"},
    }


def preview(identifier, request):
    """`request` is {"result_id", "config"}: ring skills and world type come from that calculation's inputs, the
    same ones Simulate uses. A bare config, or a calculation saved without its inputs, uses the current inputs; the
    latter also gets a blocker, since Simulate needs that calculation's own inputs."""
    from scouter import profiles

    data = profiles.load(identifier)
    legacy, record = False, None
    if isinstance(request, dict) and set(request) == {"result_id", "config"}:
        record = next((r for r in data["history"] if r["id"] == request["result_id"]), None)
        if record is None:
            raise ValueError("Choose an existing saved calculation")
        legacy = "input" not in record
        user, config = record.get("input") or profiles.effective(data), request["config"]
    else:
        user, config = profiles.effective(data), request
    ctx = context(_gear(identifier), user, record)
    result = swap.compute(data["class_info"], config, ctx)
    if not legacy:
        result["blockers"].extend(swap.scenario_blockers(user, result))
    # What the editor shows about rentals and sets follows the same calculation as the totals.
    result.update(interactive=ctx["interactive"], weapon=(ctx["fixed"] or [None])[0], weapon_saved=ctx["weapon_saved"])
    if legacy:
        result["blockers"].append(NO_INPUTS)
    return result
