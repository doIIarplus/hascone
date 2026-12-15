"""Hyper Stat (and optionally Legion) allocation with the most boss FD, from a saved Scouter calculation.

Every stat Scouter scores lands in an additive pool (stats, Damage + Boss, ATT, Critical Damage) or in
the IED defense term. A saved result's efficiencies give each pool's size (+1 to a pool of P is 1/P more
damage) and ignoreDefConst gives the defense term, so any allocation's FD follows exactly, per pool,
without re-deriving the class formula. Critical Rate only has to reach 100%; with Legion
on, Vicious Shot classes also get Critical Damage from it.

Hyper stats and Legion each have their own point budget but share the pools. Levels of both travel in one
dict, Legion's under "legion.<key>" (see `merged`); a missing key is level 0. With Legion off every Legion
stat is simply fixed at 0, so there is one search for both cases.
"""

import copy
import functools
import itertools
import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from utils.payload_data import read_payload_json

ARCHERS = {"Bowmaster", "Marksman", "Pathfinder", "Wind Archer", "Mercedes", "Wild Hunter", "Kain"}
DEFENSES = ("300", "380")
# Scouter input fields whose scanned totals already include the hyper stat.
FIELDS = {
    "crit_rate": "critical",
    "crit_damage": "criticalDmg",
    "ied": "ignoreDef",
    "damage": "dmg",
    "boss_damage": "bossDmg",
    "normal_damage": "normalDmg",
    "attack": "atkBase",
    "arcane_power": "arcaneForce",
}
# The ones the Legion board adds to as well, and Buff Duration, which only it has.
LEGION_FIELDS = {
    **{key: FIELDS[key] for key in ("crit_rate", "crit_damage", "ied", "boss_damage", "normal_damage")},
    "buff_duration": "buffDuration",
}
# Critical Damage % that 1% Critical Rate is worth under Vicious Shot. Measured 2026-12-15 on a Mercedes at
# 185% crit: -40, -20, +20 and +40 crit moved FD exactly linearly.
VICIOUS_SHOT = 0.294
# FD per Legion point of Buff Duration. Mean of three MapleScouter simulations of -40 on 2026-12-14: Demon
# Slayer 0.0072%, Bishop 0.0071%, Night Walker 0.0089%. Real gains come in class-specific steps that aren't
# modelled, so it is treated as linear.
BUFF_DURATION_FD = 0.000077
# How far Buff Duration stays from the class's main and secondary stat (see `_buff_duration`). Wide enough
# that the stat pool growing as it is filled doesn't reverse the order.
BUFF_DURATION_MARGIN = 0.02
# Allocations this close in log FD count as equal; the one closer to the current levels wins.
TIE = 1e-9
# How far (log FD) the joint search may stay below its own upper bound before it checks every allocation between.
CLOSE = 1e-5
LEGION = "legion."
CRIT = ("crit_rate", LEGION + "crit_rate")


@functools.cache
def table():
    return read_payload_json("src/hyperstats/data/hyper_stats.json")


@functools.cache
def stats():
    return {s["key"]: s for s in table()["stats"]}


@functools.cache
def legion_table():
    return read_payload_json("src/hyperstats/data/legion_stats.json")


@functools.cache
def legion_stats():
    return {s["key"]: s for s in legion_table()["stats"]}


def merged(levels, legion):
    """Hyper and Legion levels in one dict, Legion's prefixed."""
    return {**levels, **{LEGION + key: level for key, level in legion.items()}}


def split(levels):
    """(hyper levels, Legion levels) from a merged dict."""
    hyper = {k: v for k, v in levels.items() if not k.startswith(LEGION)}
    return hyper, {k.removeprefix(LEGION): v for k, v in levels.items() if k.startswith(LEGION)}


def value(stat, level):
    return stat["values"][level - 1] if level else 0


def amount(key, level):
    """The in-game bonus of a merged key at a level."""
    if key.startswith(LEGION):
        return legion_stats()[key.removeprefix(LEGION)]["per_point"] * level
    return value(stats()[key], level)


def total_points(level):
    return sum(3 + (lv - 140) // 10 for lv in range(140, min(int(float(level)), 300) + 1))


def spent(levels):
    costs = table()["costs"]
    return sum(sum(costs[:level]) for level in levels.values())


def stat_fields(info):
    """Hyper STR/DEX/INT/LUK keys the class scores, mapped to their "% not applied" input."""
    pairs = zip((info["main"], info["sub"], info["sub2"]), ("mainStatAbs", "subStatAbs", "ssubStatAbs"))
    return {name.lower(): field for name, field in pairs if name in ("STR", "DEX", "INT", "LUK")}


def legion_stat_fields(info):
    """Legion STR/DEX/INT/LUK keys the class scores, mapped to their base stat input. Unlike hyper stats
    they are multiplied by the character's stat %, and scans leave them out of the "% not applied" total."""
    return {key: field.replace("Abs", "Base") for key, field in stat_fields(info).items()}


def legion_attack(info):
    return "magic_attack" if info["main"] == "INT" else "attack"


def fields(info):
    """Merged key -> the Scouter input field whose scanned total includes it."""
    legion = {**legion_stat_fields(info), legion_attack(info): FIELDS["attack"], **LEGION_FIELDS}
    return {**stat_fields(info), **FIELDS, **{LEGION + key: name for key, name in legion.items()}}


def _by_field(info):
    """Scouter input field -> the merged keys adding to it, hyper first."""
    grouped = {}
    for key, name in fields(info).items():
        grouped.setdefault(name, []).append(key)
    return grouped


def blocked(info):
    if info["main"] == "HP":
        return f"{info['name']} isn't supported: HP is the main stat, and the optimizer can't value Hyper HP."
    return None


def default_keep(info):
    """Only Critical Rate: crit needs (and, for Vicious Shot classes, rewards) more than the optimizer sees."""
    return ["crit_rate"]


def number(raw):
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


# Smallest FD gain (%) MapleScouter can confirm. It rounds stats to whole numbers, which moves a verified
# result by up to ~0.005% (a +0.0005% local estimate came back as -0.005%); changes are exact above that.
MIN_GAIN = 0.02
# Smallest FD gain (%) worth suggesting. Gains from here to MIN_GAIN come with a note; anything under it is
# within the joint search's own tolerance (CLOSE), would show as 0, and counts as "already optimized".
SHOWN_GAIN = 0.001


def too_small(gain):
    """The note for a suggestion whose gain is too small for MapleScouter to confirm, else None."""
    if SHOWN_GAIN <= gain < MIN_GAIN:
        return f"This gains only {gain:+.4f}% FD, too small for MapleScouter to confirm (under {MIN_GAIN:g}%)."
    return None


def scanned(user, field):
    """A scanned Scouter input field as a number; a blank one can't be changed by a suggestion."""
    value = number(user["stat"].get(field))
    if value is None:
        raise ValueError(f"Your saved calculation has no {field} value. Fill it in and calculate again.")
    return value


def _whole(raw, top, label, low=0):
    """A whole number from low to top; `label` names it in the error."""
    n = None if isinstance(raw, bool) else number(raw)
    if n is None or not n.is_integer() or not low <= n <= top:
        raise ValueError(f"{label} must be a whole number from {low} to {top}")
    return int(n)


def _clean_legion(raw):
    """Legion settings; none at all (settings saved before Legion existed) means off."""
    table_ = legion_stats()
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or set(raw) - {"enabled", "points", "levels", "lock", "restore_keep"}:
        raise ValueError("Enter Legion stats as an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("Include Legion stats must be on or off")
    # Only the page uses this: switching Legion off ticks Keep on hyper Critical Rate again.
    restore_keep = raw.get("restore_keep", False)
    if not isinstance(restore_keep, bool):
        raise ValueError("restore_keep must be true or false")
    levels = raw.get("levels") or {}
    if not isinstance(levels, dict) or set(levels) - set(table_):
        raise ValueError("Unsupported Legion stat")
    lock = raw.get("lock") or []
    if not isinstance(lock, list) or not all(isinstance(k, str) and k in table_ for k in lock):
        raise ValueError("Unsupported Legion stat in Lock")
    return {
        "enabled": enabled,
        "points": _whole(raw.get("points", 0), legion_table()["max_points"], "Legion points", int(enabled)),
        "levels": {k: _whole(levels.get(k, 0), s["max"], f"Legion {s['label']}") for k, s in table_.items()},
        "lock": set(lock),
        "restore_keep": restore_keep,
    }


def clean(request):
    if not isinstance(request, dict):
        raise ValueError("Enter hyper stats as an object")
    table_ = stats()
    raw_levels = request.get("levels") or {}
    if not isinstance(raw_levels, dict) or set(raw_levels) - set(table_):
        raise ValueError("Unsupported hyper stat")
    levels = {k: _whole(raw_levels.get(k, 0), len(s["values"]), s["label"]) for k, s in table_.items()}
    keep = request.get("keep") or []
    if not isinstance(keep, list) or set(keep) - set(table_):
        raise ValueError("Unsupported hyper stat in Keep")
    defense = str(request.get("defense", "380"))
    if defense not in DEFENSES:
        raise ValueError("Defense must be 300 or 380")
    legion = _clean_legion(request.get("legion"))
    crit = None
    if "crit_rate" not in keep or legion["enabled"] and "crit_rate" not in legion["lock"]:
        raw = request.get("crit_rate")
        crit = None if isinstance(raw, bool) else number(raw)
        if crit is None or not 0 <= crit <= 1000:
            raise ValueError("Enter your in-combat Critical Rate (0–1000%)")
    return {
        "levels": levels,
        "keep": set(keep),
        "defense": defense,
        "crit_rate": crit,
        "legion": legion,
    }


def _buff_duration(info, class_stats):
    """FD per Legion point of Buff Duration, kept between the class's main and secondary stat.

    The user's rule is main stat, then Buff Duration, then secondary stat. Secondary stat can be worth
    slightly more than the measured average, so that is raised just over it. A stat worth about as much as
    the main one (Xenon's) counts as a main stat."""
    point = {k: size * legion_stats()[k]["per_point"] for k, size in class_stats.items()}
    main = point.pop(info["main"].lower())
    above_secondary = max((v for v in point.values() if v < main / 2), default=0) * (1 + BUFF_DURATION_MARGIN)
    return min(max(BUFF_DURATION_FD, above_secondary), main * (1 - BUFF_DURATION_MARGIN))


def coefficients(info, calculated, legion=False):
    """Damage gained per unit of each pool. `legion` adds what only counts with Legion stats included."""
    eff = calculated.get("specEfficiency") or {}

    def positive(source, key):
        number = source.get(key)
        if (
            isinstance(number, bool)
            or not isinstance(number, (int, float))
            or not math.isfinite(number)
            or number <= 0
        ):
            raise ValueError(f"Calculate Scouter again; {key} is unavailable.")
        return number

    # A +1% IED line raises the defense term k = 1 - d(1 - IED) by eff, which pins k down:
    # eff = 0.01(1 - k) / k. Newer Scouter responses no longer include ignoreDefConst itself.
    ied = {"300": positive(eff, "igreff1"), "380": positive(eff, "igreff1_380")}
    board = {}
    if legion:
        board = {k: positive(eff, f.replace("Base", "eff1")) for k, f in legion_stat_fields(info).items()}
    return {
        "stats": {key: positive(eff, field + "eff1") for key, field in stat_fields(info).items()},
        "legion_stats": board,
        "damage": positive(eff, "dmgeff1"),
        "attack": positive(eff, "atkeff1"),
        "crit_damage": positive(eff, "cridmgeff1"),
        "ied": {d: 1 - e / (0.01 + e) for d, e in ied.items()},
        "legion_attack": legion_attack(info),
        "vicious_shot": VICIOUS_SHOT if legion and info["name"] in ARCHERS else 0,
        "buff_duration": _buff_duration(info, board) if legion else 0,
    }


def _ied(const, old, new):
    """Scouter's defense term after swapping IED old -> new (IED stacks multiplicatively)."""
    return (1 - (1 - const) * (1 - new / 100) / (1 - old / 100)) / const


def _stack(a, b):
    """Two IED sources as one."""
    return a + b - a * b / 100


@dataclass(frozen=True)
class Pool:
    """Stats that share one damage term. A source's part is the weighted sum of its stats' bonuses over
    `base`; `ratio(hyper part, Legion part)` is the damage against the current levels."""

    weights: dict
    ratio: Callable
    base: dict = field(default_factory=dict)

    def keys(self, legion):
        return [k for k in self.weights if k.startswith(LEGION) == legion]

    def part(self, levels, legion):
        return sum(
            self.weights[k] * (amount(k, levels.get(k, 0)) - amount(k, self.base.get(k, 0)))
            for k in self.keys(legion)
        )

    def factor(self, levels):
        return self.ratio(self.part(levels, False), self.part(levels, True))


def _pools(co, current, defense):
    """Every damage pool by name."""

    def additive(weights, size):
        return Pool(weights, lambda hyper, legion: 1 + size * (hyper + legion), current)

    worn = _stack(*(amount(k, current.get(k, 0)) for k in ("ied", LEGION + "ied")))
    crit = {"crit_damage": 1, LEGION + "crit_damage": 1, **dict.fromkeys(CRIT, co["vicious_shot"])}
    return {
        "stats": additive({**co["stats"], **{LEGION + k: size for k, size in co["legion_stats"].items()}}, 1),
        "damage": additive(dict.fromkeys(("damage", "boss_damage", LEGION + "boss_damage"), 1), co["damage"]),
        "attack": additive(dict.fromkeys(("attack", LEGION + co["legion_attack"]), 1), co["attack"]),
        "crit": additive(crit, co["crit_damage"]),
        "ied": Pool(
            {"ied": 1, LEGION + "ied": 1},
            lambda hyper, legion: _ied(co["ied"][defense], worn, _stack(hyper, legion)),
        ),
        "buff_duration": additive({LEGION + "buff_duration": 1}, co["buff_duration"]),
    }


def fd_percent(co, current, levels, defense):
    ratio = 1.0
    for pool in _pools(co, current, defense).values():
        ratio *= pool.factor(levels)
    return (ratio - 1) * 100


def top(key):
    if key.startswith(LEGION):
        return legion_stats()[key.removeprefix(LEGION)]["max"]
    return len(stats()[key]["values"])


def _cost(key, level):
    return level if key.startswith(LEGION) else spent({key: level})


@dataclass(frozen=True)
class Choices:
    """A pool's options. Row i spends hyper[i] hyper points on the levels rows[i], column j spends legion[j]
    Legion points on columns[j], and score[i, j] is their log FD together."""

    hyper: np.ndarray
    legion: np.ndarray
    score: np.ndarray
    rows: list
    columns: list


def _side(pool, legion, current, allowed):
    """One source's best levels at each exact cost: {cost: (score, part, levels unchanged, levels)}."""
    keys = pool.keys(legion)
    other = pool.part(current, not legion)
    best = {}
    for combo in itertools.product(*([(_cost(k, n), n) for n in allowed[k]] for k in keys)):
        levels = {k: n for k, (_, n) in zip(keys, combo)}
        part = pool.part(levels, legion)
        ratio = pool.ratio(other, part) if legion else pool.ratio(part, other)
        if ratio <= 0:
            continue
        matches = sum(levels[k] == current[k] for k in keys)
        score = math.log(ratio) + TIE * matches
        cost = sum(c for c, _ in combo)
        if cost not in best or score > best[cost][0]:
            best[cost] = (score, part, matches, levels)
    return best


def _choices(pool, current, allowed):
    """Both sources' parts only add up inside the pool's ratio, so each source's best levels at a cost are
    best whatever the other source does."""
    hyper, legion = _side(pool, False, current, allowed), _side(pool, True, current, allowed)
    _, hyper_parts, hyper_matches, rows = zip(*hyper.values())
    _, legion_parts, legion_matches, columns = zip(*legion.values())
    ratio = pool.ratio(np.array(hyper_parts, float)[:, None], np.array(legion_parts, float)[None, :])
    score = np.full(ratio.shape, -np.inf)
    np.log(ratio, out=score, where=ratio > 0)
    score += TIE * np.add.outer(hyper_matches, legion_matches)
    return Choices(np.array(list(hyper)), np.array(list(legion)), score, rows, columns)


class _Knapsack:
    """Highest total score of one option from each (costs, scores) group, at every exact cost."""

    def __init__(self, budget):
        self.best = np.full(budget + 1, -np.inf)
        self.best[0] = 0.0
        self.groups = []

    def add(self, costs, scores):
        """A new knapsack with one more group."""
        budget = len(self.best) - 1
        new = _Knapsack(budget)
        new.best[0] = -np.inf
        pick = np.full(budget + 1, -1)
        highest = -math.inf
        for n in np.argsort(costs, kind="stable").tolist():
            cost, score = int(costs[n]), float(scores[n])
            # An option that scores no more than a cheaper one is never needed.
            if cost > budget or score <= highest:
                continue
            highest = score
            candidate = self.best[: budget + 1 - cost] + score
            better = candidate > new.best[cost:]
            new.best[cost:][better], pick[cost:][better] = candidate[better], n
        new.groups = [*self.groups, (costs, pick)]
        return new

    def solve(self):
        """(score, the option taken from each group), or None when nothing fits."""
        cost = int(np.argmax(self.best))
        score, taken = float(self.best[cost]), []
        if score == -math.inf:
            return None
        for costs, pick in reversed(self.groups):
            taken.append(int(pick[cost]))
            cost -= int(costs[taken[-1]])
        return score, taken[::-1]


def _best_options(groups, budget):
    return functools.reduce(lambda sack, group: sack.add(*group), groups, _Knapsack(budget)).solve()


@dataclass(frozen=True)
class Plan:
    """The best allocation at one price per Legion point."""

    price: float
    points: int  # Legion points it spends
    bound: float  # no allocation within both budgets scores more than this
    rows: list
    columns: list


def _exhaust(pools, price, hyper_budget, legion_budget, floor):
    """(score, rows, columns) of the best allocation scoring over `floor`, or None.

    Works back through the pools from what the priced knapsack says the rest can still add, so only the few
    allocations between `floor` and the upper bound are followed. Those with the same points left are merged."""
    nets = [c.score - price * c.legion for c in pools]
    rest = [np.zeros(hyper_budget + 1)]
    sack = _Knapsack(hyper_budget)
    for c, net in zip(pools, nets):
        sack = sack.add(c.hyper, net.max(axis=1))
        rest.append(np.maximum.accumulate(sack.best))
    need = floor - price * legion_budget
    # (hyper points left, Legion points left) -> (net score so far, options taken so far, last pool first)
    states = {(hyper_budget, legion_budget): (0.0, ())}
    for c, net, before in zip(reversed(pools), reversed(nets), reversed(rest[:-1])):
        order = np.argsort(c.hyper, kind="stable")
        cheaper = np.maximum.accumulate(net[order], axis=0)
        useful = np.ones(len(order), bool)
        useful[1:] = (net[order][1:] > cheaper[:-1]).any(axis=1)
        rows = order[useful]
        costs, new = c.hyper[rows], {}
        for (hyper, legion), (score, taken) in states.items():
            fits = int(np.searchsorted(costs, hyper, side="right"))
            total = score + net[rows[:fits]]
            possible = total + before[hyper - costs[:fits]][:, None] > need
            possible &= c.legion <= legion
            for i, j in np.argwhere(possible).tolist():
                left = hyper - int(costs[i]), legion - int(c.legion[j])
                if left not in new or total[i, j] > new[left][0]:
                    new[left] = float(total[i, j]), (*taken, (int(rows[i]), j))
        states = new
    best = max(((score - price * left, taken) for (_, left), (score, taken) in states.items()), default=None)
    if best is None or best[0] <= need:
        return None
    rows, columns = zip(*reversed(best[1]))
    return best[0] + price * legion_budget, rows, columns


def search(shared, branches, hyper_budget, legion_budget):
    """(levels, score, upper bound) of the best allocation within both budgets; levels is None if none fits.

    `branches` are alternative versions of one pool, the one holding Critical Rate; the rest are `shared`.
    Charging a price per Legion point turns the two budgets into one exact hyper point knapsack, whose value
    bounds the real problem from above. For each branch the price is narrowed to where the Legion budget is
    just met, then the plans on both sides of it are improved by solving one source at a time exactly. If
    that still leaves room under the bound, `_exhaust` settles it. Branches whose bound can't beat the best
    allocation found so far are skipped.
    """
    solved = {}

    def priced(price, branch):
        if price not in solved:
            sack, columns = _Knapsack(hyper_budget), []
            for c in shared:
                net = c.score - price * c.legion
                sack = sack.add(c.hyper, net.max(axis=1))
                columns.append(net.argmax(axis=1))
            solved[price] = sack, columns
        sack, columns = solved[price]
        net = branch.score - price * branch.legion
        found = sack.add(branch.hyper, net.max(axis=1)).solve()
        if found is None:
            return None
        score, rows = found
        chosen = [int(best[i]) for best, i in zip([*columns, net.argmax(axis=1)], rows)]
        points = sum(int(c.legion[j]) for c, j in zip([*shared, branch], chosen))
        return Plan(price, points, score + price * legion_budget, rows, chosen)

    def improve(pools, plan):
        rows, score = plan.rows, -math.inf
        while True:
            legion = [(c.legion, c.score[i]) for c, i in zip(pools, rows)]
            _, columns = _best_options(legion, legion_budget)
            hyper = [(c.hyper, c.score[:, j]) for c, j in zip(pools, columns)]
            new, rows = _best_options(hyper, hyper_budget)
            if new <= score + 1e-12:
                return new, rows, columns
            score = new

    best, bound, levels = -math.inf, -math.inf, None
    free = [(plan, n) for n, branch in enumerate(branches) if (plan := priced(0.0, branch))]
    for low, n in sorted(free, key=lambda item: -item[0].bound):
        branch = branches[n]
        pools = [*shared, branch]
        if low.points <= legion_budget:
            limit, found = low.bound, [(low.bound, low.rows, low.columns)]
        else:
            limit = min(priced(price, branch).bound for price in list(solved))
            if limit <= best:
                continue
            # One log FD per point is far more than any stat gives, so this plan spends as little as it can.
            high = priced(1.0, branch)
            if high.points > legion_budget:
                continue
            while True:
                # Where the two plans are worth the same; no plan worth more there means the bound is tight.
                worth = [plan.bound - plan.price * (legion_budget - plan.points) for plan in (low, high)]
                price = (worth[0] - worth[1]) / (low.points - high.points)
                middle = priced(price, branch)
                if middle.bound <= worth[0] + price * (legion_budget - low.points) + 1e-10:
                    break
                low, high = (middle, high) if middle.points > legion_budget else (low, middle)
            limit = min(limit, middle.bound)
            found = [improve(pools, plan) for plan in (low, high)]
            reached = max(best, *(score for score, _, _ in found))
            if limit - reached > CLOSE:
                better = _exhaust(pools, middle.price, hyper_budget, legion_budget, reached)
                limit = better[0] if better else reached
                found += [better] if better else []
        bound = max(bound, limit)
        for score, rows, columns in found:
            if score > best:
                best = score
                levels = {
                    k: level
                    for c, i, j in zip(pools, rows, columns)
                    for k, level in {**c.rows[i], **c.columns[j]}.items()
                }
    return levels, best, max(bound, best)


def _crit_total(levels):
    return sum(amount(k, levels[k]) for k in CRIT)


def _crit_levels(current, fixed, budgets=None):
    """The hyper and the Legion Critical Rate levels to choose from: the current one if fixed, else every
    level, or with `budgets` (hyper, Legion) every level that source can pay for next to its fixed stats."""
    choices = []
    for n, key in enumerate(CRIT):
        if key in fixed:
            choices.append([current[key]])
            continue
        levels = range(top(key) + 1)
        if budgets:
            kept = sum(_cost(k, current[k]) for k in fixed if k.startswith(LEGION) == key.startswith(LEGION))
            levels = [level for level in levels if _cost(key, level) <= budgets[n] - kept]
        choices.append(levels)
    return choices


def _crit_floors(levels, without):
    """The lowest (hyper, Legion) Critical Rate levels that together reach 100% in combat, one pair per
    useful Legion level: one level less of either falls short. The highest pair when 100% is out of reach.
    `without` is the in-combat crit with neither source."""
    hyper, legion = levels
    pairs = []
    for column in legion:
        for row in hyper:
            if without + amount(CRIT[0], row) + amount(CRIT[1], column) >= 100 - 1e-9:
                if not pairs or row < pairs[-1][0]:
                    pairs.append((row, column))
                break
    return pairs or [(hyper[-1], legion[-1])]


def _short_of_100(levels, without):
    """The highest in-combat crit these levels reach when it's under 100%, else None."""
    highest = without + sum(amount(k, options[-1]) for k, options in zip(CRIT, levels))
    return highest if highest < 100 - 1e-9 else None


def _problem(co, current, fixed, defense, crit_floors):
    """`search`'s pools: every stat either fixed at its current level or free. Legion stats worth nothing
    go to 0; hyper stats worth nothing keep their level when the points aren't needed."""
    pools = _pools(co, current, defense)
    valued = {k for pool in pools.values() for k in pool.weights}
    worth_nothing = [k for k in current if k not in valued]
    allowed = {k: range(top(k) + 1) for k in current}
    allowed.update({k: [0] for k in worth_nothing if k.startswith(LEGION)})
    allowed.update({k: [current[k]] for k in fixed})
    shared = [_choices(pool, current, allowed) for name, pool in pools.items() if name != "crit"]
    shared += [
        _choices(Pool({k: 0}, lambda hyper, legion: 1 + hyper + legion), current, allowed)
        for k in worth_nothing
    ]
    branches = []
    for floors in crit_floors:
        # Crit over the floor is only worth buying when it's valued.
        levels = {
            k: [n for n in allowed[k] if n >= low] if co["vicious_shot"] else [low]
            for k, low in zip(CRIT, floors)
        }
        branches.append(_choices(pools["crit"], current, {**allowed, **levels}))
    return shared, branches


def _mismatches(info, user, current, legion_on, crit_rate):
    checks = [
        (keys, number(user["stat"].get(name)), "", f"scanned {name}")
        for name, keys in _by_field(info).items()
    ]
    checks.append((CRIT, crit_rate, "%", "in-combat Critical Rate"))
    problems = []
    for keys, have, unit, where in checks:
        bonuses = [amount(k, current[k]) for k in keys]
        total = functools.reduce(_stack, bonuses) if "ied" in keys else sum(bonuses)
        if have is None or total <= have + 1e-9:
            continue
        used = [k for k in keys if current[k]] or keys[:1]
        sources = " + ".join(dict.fromkeys("Legion" if k.startswith(LEGION) else "Hyper" for k in used))
        label = {**legion_stats(), **stats()}[used[0].removeprefix(LEGION)]["label"]
        problems.append(f"{sources} {label} (+{total:g}{unit}) is more than your {where} ({have:g}{unit}).")
    if problems:
        board = " and the Legion board" if legion_on else ""
        problems.append(f"Enter the levels of the hyper stat preset{board} you scanned with.")
    return problems


def optimize(info, user, calculated, request):
    if message := blocked(info):
        raise ValueError(message)
    req = clean(request)
    legion, crit_rate, defense = req["legion"], req["crit_rate"], req["defense"]
    on = legion["enabled"]
    current = merged(req["levels"], legion["levels"] if on else dict.fromkeys(legion_stats(), 0))
    budget, legion_budget = total_points(user["stat"]["level"]), legion["points"] if on else 0

    def described(levels):
        hyper, board = split(levels)
        found = {"levels": hyper, "cost": spent(hyper)}
        return {**found, "legion": {"levels": board, "cost": sum(board.values())}} if on else found

    result = {
        "budget": budget,
        "current": described(current),
        "defense": defense,
        "warnings": [],
        "blockers": [],
    }
    if on:
        result["legion_budget"] = legion_budget
    used, points = spent(req["levels"]), sum(legion["levels"].values())
    if used > budget:
        level = int(float(user["stat"]["level"]))
        result["blockers"].append(
            f"These levels cost {used:,} points; a level {level} character has {budget:,}."
        )
    if on and points > legion_budget:
        result["blockers"].append(
            f"This Legion board uses {points:,} points; you entered {legion_budget:,} Legion points."
        )
    result["blockers"] += _mismatches(info, user, current, on, crit_rate)
    if result["blockers"]:
        return result

    co = coefficients(info, calculated, on)
    fixed = req["keep"] | {LEGION + k for k in (legion["lock"] if on else legion_stats())}
    if crit_rate is None:  # every source of Critical Rate stays put
        floors = [tuple(current[k] for k in CRIT)]
    else:
        # With Legion on, 100% comes before everything else, so crit takes what both budgets can give it.
        budgets = (budget, legion_budget) if on else None
        levels, without = _crit_levels(current, fixed, budgets), crit_rate - _crit_total(current)
        floors = _crit_floors(levels, without)
        short = _short_of_100(levels, without)
        if short is not None and on:
            held = _short_of_100(_crit_levels(current, set(), budgets), without) is None
            reason = (
                "Your kept and locked stats stop it from reaching 100%."
                if held
                else "That is the most hyper stats and your Legion points can give."
            )
            result["warnings"].append(f"Critical Rate only gets to {short:g}%. {reason}")
        elif short is not None:
            result["warnings"].append("Critical Rate stays under 100% even at the max hyper level.")
    found, _, _ = search(*_problem(co, current, fixed, defense, floors), budget, legion_budget)
    if found is None:
        result["blockers"].append(
            "The kept stats and the Critical Rate needed for 100% cost more points than you have."
        )
        return result
    suggested = {k: found[k] for k in current}

    gain = fd_percent(co, current, suggested, defense)
    crit_change = _crit_total(suggested) - _crit_total(current)
    # Reaching 100% Critical Rate is a fix, so it stays even with no FD gain. Anything else that gains too
    # little is "already optimized", including a lower Critical Rate that frees points with nothing to buy.
    if not (crit_change > 0 and crit_rate is not None and crit_rate < 100) and gain < SHOWN_GAIN:
        if crit_change < 0 and not co["vicious_shot"]:
            result["warnings"].append(_spare_crit(current, suggested, on))
        suggested = dict(current)
    elif message := too_small(gain):
        result["warnings"].append(message)
    result.update(
        suggested=described(suggested),
        fd_percent={d: fd_percent(co, current, suggested, d) for d in DEFENSES},
        already_optimized=suggested == current,
    )
    return result


def _spare_crit(current, suggested, on):
    hyper, legion = (suggested[k] for k in CRIT)
    if on:
        return (f"Hyper Critical Rate level {hyper} and {legion} Legion points in Critical Rate would still "
                "keep you at 100%, but nothing here improves FD enough to measure.")
    freed = _cost(CRIT[0], current[CRIT[0]]) - _cost(CRIT[0], hyper)
    return (f"Critical Rate level {hyper} would still keep you at 100% and free {freed:,} points, "
            "but nothing here improves FD enough to measure.")


def apply(info, user, current, suggested):
    """Scouter input with the suggested levels (merged hyper and Legion) in place of the current ones."""
    user = copy.deepcopy(user)
    for name, keys in _by_field(info).items():
        moves = [(amount(k, current.get(k, 0)), amount(k, suggested.get(k, 0))) for k in keys]
        if all(old == new for old, new in moves):
            continue
        before = updated = scanned(user, name)
        for old, new in moves:
            if "ied" in keys:
                updated = 100 - (100 - updated) * (1 - new / 100) / (1 - old / 100)
            else:
                updated = updated + new - old
        if CRIT[0] in keys:
            # The in-combat rate may exceed the scan, but MapleScouter rejects an input under 100%.
            updated = max(updated, min(before, 100))
        user["stat"][name] = format(round(updated, 10), ".12g")
    return user
