"""Which stat goes on which HEXA Stat line, from a saved Scouter calculation.

Each core's line levels are locked until it is reset (5 / 6 / 9 stays 5 / 6 / 9); only the stat on
each line can change. In-game rules: within a core the three stats differ, a stat can be the main line
of only one core, and a stat can be an additional line on at most two cores. Every HEXA stat lands in a pool the Hyper stats optimizer already values from a saved
result's efficiencies (main stat, Damage + Boss, ATT, Critical Damage, the IED defense term), so
each assignment's FD follows exactly per pool. A core has at most 6 x 5 x 4 = 120 assignments, so
every combination of up to three cores is scored.
"""

import copy
import functools
import itertools
import math

import numpy as np

from hyperstats import optimizer as hyper
from utils.payload_data import read_payload_json

DEFENSES = hyper.DEFENSES
KINDS = ("main", "additional", "additional")
# Scouter input fields whose scanned totals already include the HEXA stat (main stat is per class).
FIELDS = {"crit_damage": "criticalDmg", "boss_damage": "bossDmg", "damage": "dmg", "attack": "atkBase"}
# Vector slots: main stat, Damage + Boss, ATT, Critical Damage, log of the IED "defense left" product.
SLOT = {"main_stat": 0, "damage": 1, "boss_damage": 1, "attack": 2, "crit_damage": 3, "ied": 4}
# Assignments this close in log FD count as equal; the one closer to the current stats wins.
TIE = 1e-9


@functools.cache
def table():
    return read_payload_json("src/hexastat/data/hexa_stat.json")


@functools.cache
def stats():
    return {s["key"]: s for s in table()["stats"]}


@functools.cache
def keys():
    return tuple(stats())


def class_stats(info):
    """The stat list with Main Stat labelled and valued for the class."""
    special = table()["main_stat"].get(info["name"]) or {"label": f"Main Stat ({info['main']})"}
    return [{**s, **special} if s["key"] == "main_stat" else dict(s) for s in table()["stats"]]


def per_unit(info, key):
    if key == "main_stat":
        return table()["main_stat"].get(info["name"], stats()[key])["per_unit"]
    return stats()[key]["per_unit"]


def line_value(info, key, kind, level):
    return round(per_unit(info, key) * table()["units"][kind][level - 1], 10) if level else 0.0


def pinned(info):
    """Stats that stay on the lines they're on: Demon Avenger's Max HP can't be valued."""
    return {"main_stat"} if info["main"] == "HP" else set()


def note(info):
    if pinned(info):
        return (
            f"{info['name']}: Main Stat (Max HP) lines stay where they are, and no other line is "
            "suggested Max HP, because the optimizer can't value HEXA HP."
        )
    return None


def stat_fields(info):
    """Scouter "% not applied" fields that HEXA main stat raises."""
    if pinned(info):
        return []
    found = hyper.stat_fields(info)
    if info["name"] == "Xenon":
        return list(found.values())
    return [found[info["main"].lower()]]


def lines(core):
    return [core["main"], *core["additional"]]


def levels(core):
    return tuple(line["level"] for line in lines(core))


def core_stats(core):
    return tuple(line["stat"] for line in lines(core))


def make_core(stats_, levels_):
    main, *extra = ({"stat": s, "level": lv} for s, lv in zip(stats_, levels_))
    return {"main": main, "additional": extra}


def clean(request, info=None):
    """Validated settings. With `info`, rule messages name stats the way the tab does (Main Stat (INT))."""
    names = {s["key"]: s["label"] for s in (class_stats(info) if info else table()["stats"])}
    if not isinstance(request, dict):
        raise ValueError("Enter HEXA Stat cores as an object")
    cores = request.get("cores")
    top, points, most = table()["max_level"], table()["max_points"], table()["max_cores"]
    if not isinstance(cores, list) or not 1 <= len(cores) <= most:
        raise ValueError(f"Enter 1 to {most} HEXA Stat cores")
    cleaned = []
    for n, core in enumerate(cores, 1):
        extra = core.get("additional") if isinstance(core, dict) else None
        if not isinstance(core, dict) or not isinstance(extra, list) or len(extra) != 2:
            raise ValueError(f"Core {n} needs a main line and two additional lines")
        line_list = []
        for line in (core.get("main"), *extra):
            if not isinstance(line, dict) or line.get("stat") not in stats():
                raise ValueError(f"Core {n} has an unsupported stat")
            raw = line.get("level")
            level = None if isinstance(raw, bool) else hyper.number(raw)
            if level is None or not level.is_integer() or not 0 <= level <= top:
                raise ValueError(f"Core {n} line levels must be whole numbers from 0 to {top}")
            line_list.append({"stat": line["stat"], "level": int(level)})
        if len({line["stat"] for line in line_list}) < 3:
            raise ValueError(f"Core {n} uses a stat more than once")
        if sum(line["level"] for line in line_list) > points:
            raise ValueError(f"Core {n} has more than {points} points")
        cleaned.append({"main": line_list[0], "additional": line_list[1:]})
    mains = [core["main"]["stat"] for core in cleaned]
    if len(set(mains)) < len(mains):
        raise ValueError("A stat can be the main line of only one core")
    limit = table()["max_additional_uses"]
    extras = [line["stat"] for core in cleaned for line in core["additional"]]
    for key in dict.fromkeys(extras):
        if extras.count(key) > limit:
            raise ValueError(f"{names[key]} can be an additional line on at most {limit} cores")
    defense = str(request.get("defense", "380"))
    if defense not in DEFENSES:
        raise ValueError("Defense must be 300 or 380")
    return {"cores": cleaned, "defense": defense}


def coefficients(info, calculated):
    co = hyper.coefficients(info, calculated)
    if pinned(info):
        main = 0.0
    elif info["name"] == "Xenon":
        main = sum(co["stats"].values())  # each unit raises STR, DEX and LUK alike
    else:
        main = co["stats"][info["main"].lower()]
    return {
        "main_stat": main,
        "damage": co["damage"],
        "attack": co["attack"],
        "crit_damage": co["crit_damage"],
        "ied": co["ied"],
    }


def vector(info, stats_, levels_):
    vec = np.zeros(5)
    for key, kind, level in zip(stats_, KINDS, levels_):
        value = line_value(info, key, kind, level)
        if key == "ied":
            vec[4] += math.log1p(-value / 100)
        else:
            vec[SLOT[key]] += value
    return vec


def total_vector(info, cores):
    return sum((vector(info, core_stats(c), levels(c)) for c in cores), np.zeros(5))


def log_ratio(co, defense, base, total):
    """log FD ratio of each total vector over the current one; -inf when a pool would drop to 0."""
    delta = np.asarray(total) - base
    k = co["ied"][defense]
    parts = (
        1 + co["main_stat"] * delta[..., 0],
        1 + co["damage"] * delta[..., 1],
        1 + co["attack"] * delta[..., 2],
        1 + co["crit_damage"] * delta[..., 3],
        (1 - (1 - k) * np.exp(delta[..., 4])) / k,
    )
    with np.errstate(divide="ignore"):
        return sum(np.log(np.maximum(p, 0.0)) for p in parts)


def fd_percent(co, info, current, cores, defense):
    base = total_vector(info, current)
    return float(np.expm1(log_ratio(co, defense, base, total_vector(info, cores))) * 100)


def options(info, core):
    """Every legal stat assignment for one core's locked levels."""
    current, lv, pins = core_stats(core), levels(core), pinned(info)
    index = {k: i for i, k in enumerate(keys())}
    perms = [
        p
        for p in itertools.permutations(keys(), 3)
        if all((p[i] == pin) == (current[i] == pin) for pin in pins for i in range(3))
    ]
    return {
        "perms": perms,
        "vecs": np.array([vector(info, p, lv) for p in perms]),
        "mains": np.array([index[p[0]] for p in perms]),
        # Which stats each assignment puts on additional lines (one column per stat).
        "adds": np.array([[k in p[1:] for k in keys()] for p in perms], dtype=np.int8),
        "matches": np.array([sum(a == b for a, b in zip(p, current)) for p in perms], dtype=float),
    }


def _search(co, defense, base, opts):
    """Indexes of the best assignment per core: the cores ahead of the last two are looped over,
    the last two are scored as one grid. Mains must differ and no stat may sit on more than
    max_additional_uses additional lines."""
    best, chosen = -np.inf, None
    limit = table()["max_additional_uses"]
    *head_opts, last = opts
    pair = head_opts.pop() if head_opts else None
    for head in itertools.product(*(range(len(o["perms"])) for o in head_opts)):
        used = [int(o["mains"][j]) for o, j in zip(head_opts, head)]
        adds = sum((o["adds"][j] for o, j in zip(head_opts, head)), np.zeros(len(keys()), dtype=np.int8))
        if len(set(used)) < len(used) or (adds > limit).any():
            continue
        vec = sum((o["vecs"][j] for o, j in zip(head_opts, head)), np.zeros(5))
        match = sum(o["matches"][j] for o, j in zip(head_opts, head))
        if pair is None:
            total, matches = vec + last["vecs"], match + last["matches"]
            ok = ~np.isin(last["mains"], used) & ((adds + last["adds"]) <= limit).all(-1)
        else:
            total = vec + pair["vecs"][:, None, :] + last["vecs"][None, :, :]
            matches = match + pair["matches"][:, None] + last["matches"][None, :]
            ok = (
                (pair["mains"][:, None] != last["mains"][None, :])
                & ~np.isin(pair["mains"], used)[:, None]
                & ~np.isin(last["mains"], used)[None, :]
                & ((adds + pair["adds"][:, None, :] + last["adds"][None, :, :]) <= limit).all(-1)
            )
        score = np.where(ok, log_ratio(co, defense, base, total) + TIE * matches, -np.inf)
        flat = int(np.argmax(score))
        if score.flat[flat] > best:
            best, chosen = score.flat[flat], (*head, *np.unravel_index(flat, score.shape))
    return None if chosen is None else [int(i) for i in chosen]


def totals(info, cores):
    """Each stat's line values across the cores: {stat: [value, ...]}."""
    found = {}
    for core in cores:
        for line, kind in zip(lines(core), KINDS):
            found.setdefault(line["stat"], []).append(line_value(info, line["stat"], kind, line["level"]))
    return found


def defense_left(found):
    """The fraction of defense the IED lines leave (they multiply, not add)."""
    return math.prod(1 - v / 100 for v in found.get("ied", []))


def _mismatches(info, user, current):
    problems, found = [], totals(info, current)
    checks = [(FIELDS[k], sum(found.get(k, [])), stats()[k]["label"]) for k in FIELDS]
    checks += [(f, sum(found.get("main_stat", [])), "Main Stat") for f in stat_fields(info)]
    checks.append(("ignoreDef", (1 - defense_left(found)) * 100, "Ignore Defense"))
    for field, hexa, label in checks:
        scanned = hyper.number(user["stat"].get(field))
        if scanned is not None and hexa > scanned + 1e-9:
            problems.append(f"HEXA {label} (+{hexa:g}) is more than your scanned {field} ({scanned:g}).")
    if problems:
        problems.append("Enter the HEXA Stat cores you had when you scanned.")
    return problems


def optimize(info, user, calculated, request):
    req = clean(request, info)
    current, defense = req["cores"], req["defense"]
    result = {"defense": defense, "current": current, "note": note(info), "warnings": [], "blockers": []}
    result["blockers"] += _mismatches(info, user, current)
    if result["blockers"]:
        return result

    co = coefficients(info, calculated)
    base = total_vector(info, current)
    opts = [options(info, core) for core in current]
    picks = _search(co, defense, base, opts)
    if picks is None:
        result["blockers"].append("No layout follows the HEXA Stat rules for these cores.")
        return result
    suggested = [make_core(o["perms"][j], levels(core)) for o, j, core in zip(opts, picks, current)]
    gain = fd_percent(co, info, current, suggested, defense)
    if gain < hyper.MIN_GAIN:
        if message := hyper.too_small(gain, "layout"):
            result["warnings"].append(message)
        suggested = copy.deepcopy(current)
    result.update(
        suggested=suggested,
        changed=[core_stats(a) != core_stats(b) for a, b in zip(current, suggested)],
        fd_percent={d: fd_percent(co, info, current, suggested, d) for d in DEFENSES},
        already_optimized=all(core_stats(a) == core_stats(b) for a, b in zip(current, suggested)),
    )
    return result


def apply(info, user, current, suggested):
    """Scouter input with the suggested HEXA stats in place of the current ones."""
    user = copy.deepcopy(user)
    old, new = totals(info, current), totals(info, suggested)
    changes = [(FIELDS[k], sum(old.get(k, [])), sum(new.get(k, []))) for k in FIELDS]
    changes += [(f, sum(old.get("main_stat", [])), sum(new.get("main_stat", []))) for f in stat_fields(info)]
    for field, before, after in changes:
        if abs(after - before) > 1e-12:
            user["stat"][field] = format(round(hyper.scanned(user, field) + after - before, 10), ".12g")
    left_old, left_new = defense_left(old), defense_left(new)
    if abs(left_new - left_old) > 1e-15:
        ied = hyper.scanned(user, "ignoreDef")
        user["stat"]["ignoreDef"] = format(round(100 - (100 - ied) * left_new / left_old, 10), ".12g")
    return user
