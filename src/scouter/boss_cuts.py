"""GMS boss cards from current API responses and the legacy client port.

Current API cards are computed upstream from the request's own isReboot flag.
The legacy client port was captured from the Reboot site. Its damage input
comes from the API, but its boss metadata and potion correction were only
checked against Reboot, so it is used for Reboot only.
"""

import hashlib
import math
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

from scouter.score_curve import damage_at_score, score_from_damage
from utils.payload_data import ROOT, read_payload_json


@lru_cache(maxsize=1)
def catalog():
    return read_payload_json("src/scouter/data/boss_catalog.json")


def arcane_multiplier(required, current):
    if not required:
        return 1.0
    ratio = current / required * 100
    for limit, value in (
        (10, 10),
        (30, 30),
        (50, 60),
        (70, 70),
        (100, 80),
        (110, 100),
        (130, 110),
        (150, 130),
    ):
        if ratio < limit:
            return value / 100
    return 1.5


def sacred_multiplier(required, current):
    if not required:
        return 1.0
    gap = current - required
    for limit, value in (
        (-90, 5),
        (-80, 10),
        (-70, 20),
        (-60, 30),
        (-50, 40),
        (-40, 50),
        (-30, 60),
        (-20, 70),
        (-10, 80),
        (0, 90),
        (10, 100),
        (20, 105),
        (30, 110),
        (40, 115),
        (50, 120),
    ):
        if gap < limit:
            return value / 100
    return 1.25


def thresholds(party_reference, party_limit):
    """Ascending website category thresholds, expressed as percentages."""
    if party_reference:
        points = (
            [(90, "3인 최소컷"), (135, "2인 최소컷"), (270, "솔플 최소컷")]
            if party_limit == 3
            else [
                (90, "6인 최소컷"),
                (127.5, "4인 최소컷"),
                (170, "3인 최소컷"),
                (255, "2인 최소컷"),
                (510, "솔플 최소컷"),
            ]
        )
    else:
        party = {
            6: [(15, "파티 최소컷"), (25, "파티격 가능")],
            3: [(30, "파티 최소컷"), (36, "파티격 가능")],
            2: [(45, "파티 최소컷"), (55, "파티격 가능")],
            1: [],
        }
        points = party.get(party_limit, []) + [(90, "솔플 최소컷"), (110, "솔플 가능"), (200, "솔플 여유컷")]
    return points


def classify(rate, party_reference, party_limit, can_enter=True):
    if not can_enter:
        return "입장 불가능"
    result = "불가능"
    for percent, label in thresholds(party_reference, party_limit):
        # Compare the original ratio, not a rounded displayed percentage.
        if rate >= percent / 100:
            result = label
    return result


def fixed(value, digits):
    """Positive finite Number.toFixed rounding, including exact half ties."""
    return format(
        Decimal.from_float(value).quantize(Decimal(10) ** -digits, rounding=ROUND_HALF_UP), f".{digits}f"
    )


def display_percent(rate, party_reference):
    value = rate * 100
    if party_reference:
        return f"[Party] {math.floor(value + 0.5)}%"
    return (str(math.floor(value + 0.5)) if value >= 1000 else fixed(value, 1 if value >= 100 else 2)) + "%"


def potion_factor(job, efficiency, elixir, minutes=20):
    """Port of the result page's expiring Sayram/Collector correction."""
    data = catalog()
    before = data["buff_specs"]["before"][job]["spec"]
    after = data["buff_specs"]["after"][job]["spec"]
    archer = job in data["archers"]
    bishop = job == "비숍"
    hp_class = job == "데몬어벤져"
    cann = job in "캐논슈터"
    special = data["special_critical"]
    e = efficiency
    sayram = (
        (1 + (0 if archer else 8) * e["cridmgeff1"])
        * (1 + (0 if bishop else 30) * e["atkeff1"])
        * (1 + (0 if bishop else 10) * e["dmgeff1"])
        * (1 + (1275 if hp_class else 0) * e["mainStateff1"])
        * (1 + (0.235 * (0 if archer else 10) * e["cridmgeff1"] if special else 0))
        * (1 + (0 if job == "와일드헌터" else 10) * e["atkPereff1"])
    )
    attack = (
        (
            60
            if job in {"루미너스", "에반"}
            else 70
            if job in {"아란", "히어로", "미하일", "아크메이지(불,독)", "아크메이지(썬,콜)", "비숍"}
            else 100
        )
        + after[6]
        - before[6]
    )
    # Signed IED composition: remove the old buff, then add its replacement.
    ied = 100 * (after[11] - before[11]) / (100 - min(after[11], before[11]))
    collector = (
        (1 + (after[13] - before[13]) * e["cridmgeff1"])
        * (1 + attack * e["atkeff1"])
        * (1 + (after[9] - before[9] + after[8] - before[8]) * e["dmgeff1"])
        * (1 + ied * e["igreff1"])
        * (
            1
            + (400 + after[0] - before[0] if hp_class else (0 if cann else 30) + after[0] - before[0])
            * e["mainStateff1"]
        )
        * (1 + ((0 if cann else 30) + after[3] - before[3]) * (e["subStateff1"] + e["ssubStateff1"]))
        * ((1 + after[10] / 100) / (1 + before[10] / 100))
        * (1 + (0.235 * (after[12] - before[12]) * e["cridmgeff1"] if special else 0))
        * (1 + (after[7] - before[7]) * e["atkPereff1"])
    )
    time = min(20, max(0.1, minutes))
    first, middle, last = min(time, 8), max(0, min(7, time - 8)), max(0, min(5, time - 15))
    full = sayram * collector * first + sayram * middle + last
    active_sayram = sayram if elixir in (1, 3) else 1
    active_collector = collector if elixir in (2, 3) else 1
    actual = active_sayram * active_collector * first + active_sayram * middle + last
    return actual / full / (active_sayram * active_collector / (sayram * collector))


NAMES = {
    "jupiter": "Jupiter",
    "kaling": "Kaling",
    "adversary": "Adversary",
    "kalos": "Kalos",
    "bardrix": "Bardrix",
    "maleficStar": "Malefic Star",
    "limbo": "Limbo",
    "seren": "Seren",
    "blackMage": "Black Mage",
    "lotus": "Lotus",
    "verusHilla": "Verus Hilla",
    "darknell": "Darknell",
    "gloom": "Gloom",
    "slime": "Guardian Angel Slime",
    "will": "Will",
    "lucid": "Lucid",
    "damien": "Damien",
}


# Bosses MapleScouter added after the bundled catalog (Korean API name -> icon key, English name). Their
# estimates come from the API alone. They always show, Challenger World bosses included: no world or
# entry rule hides them. A picture shows once boss_<difficulty>_<key>.png is in the icons folder.
API_ONLY = {
    "벨로나": ("bellona", "Bellona"),
    "메이린": ("maerin", "Mayrin"),  # MapleScouter's own picture name
    "카이": ("kai", "Kai"),
}
ICONS = ROOT / "src/scouter/data/icons"


def _api_only(name, difficulty):
    """The English name and picture, if bundled, of a boss the catalog doesn't know."""
    key, title = API_ONLY.get(name, (None, name))
    icon = f"boss_{difficulty.lower()}_{key}.png" if key else None
    return title, icon if icon and (ICONS / icon).is_file() else None


def _named(cuts):
    """Saved estimates keep the API's name for a boss added later: show its English name and picture."""
    bosses = cuts.get("bosses")
    if not isinstance(bosses, list) or not any(isinstance(b, dict) and b.get("boss") in API_ONLY for b in bosses):
        return cuts
    named = []
    for boss in bosses:
        if isinstance(boss, dict) and boss.get("boss") in API_ONLY and not boss.get("icon"):
            title, icon = _api_only(boss["boss"], str(boss.get("difficulty", "")))
            boss = {**boss, "boss": title, "icon": icon}
        named.append(boss)
    return {**cuts, "bosses": named}


def _validate_calculate_args(user, minutes, view):
    if user.get("isGMS") is not True or any(user.get(k) for k in ("isTMS", "isJMS", "isMSEA")):
        raise ValueError("Boss cuts are scoped to GMS")
    if not math.isfinite(minutes) or not 0.1 <= minutes <= 60:
        raise ValueError("Boss timer must be between 0.1 and 60 minutes")
    if view not in {"all", "relevant"}:
        raise ValueError("Boss view must be all or relevant")


def _server(user):
    return "interactive" if user.get("special", {}).get("isReboot") is False else "reboot"


def _arcane_and_sacred(user):
    # The website truncates string form fields with parseInt; numeric values
    # supplied directly to its helper retain their fractional part.
    def form_number(value):
        number = float(value)
        if not math.isfinite(number) or number < 0:
            raise ValueError("Arcane and Sacred Force must be finite nonnegative numbers")
        return number if isinstance(value, (int, float)) else int(number)

    arcane = min(form_number(user["stat"]["arcaneForce"]), catalog()["arcane_cap"])
    sacred = form_number(user["stat"]["authenticForce"])
    if any(not math.isfinite(value) or value < 0 for value in (arcane, sacred)):
        raise ValueError("Arcane and Sacred Force must be finite nonnegative numbers")
    return arcane, sacred


def _boss_adjusted_damage(boss, damage300, damage380, calculated, bonus, defense_ratio, correction, arcane, sacred, level):
    meta = boss["metadata"]
    force_arcane = arcane_multiplier(meta.get("bossArcaneForce"), arcane)
    force_sacred = sacred_multiplier(meta.get("bossAuthenticForce"), sacred)
    force_level = catalog()["level_multipliers"][str(max(-40, min(5, level - meta["bossLevel"])))] / 100
    standard_arcane = (1.1 if boss["boss"] == "검은 마법사" else 1.5) if boss.get("arcaneForce") else 1
    standard_sacred = 1.25 if boss.get("authenticForce") else 1
    damage = damage300 if boss["guard"] == 300 else damage380
    if boss["guard"] == 300 and boss["name"] == "slime":
        damage /= calculated.get("genePassConst") or 1
    if boss["guard"] == 380:
        if boss["name"] == "kaling":
            damage = calculated.get("calculatedHexaDamage_kaling") or damage380
        if bonus and boss["boss"] not in catalog()["authentic_bosses"]:
            damage *= defense_ratio
    adjusted = (
        damage
        * force_arcane
        * force_sacred
        * force_level
        / (1.2 * standard_arcane * standard_sacred)
        * correction
    )
    return adjusted, force_level, force_arcane, force_sacred


def _boss_rate(boss, adjusted, calculated):
    curve = calculated[f"spline_{boss['guard']}"]
    reference = damage_at_score(curve, boss.get("bossCut") or boss["partyBossCut"])
    rate = adjusted / (10000 if reference < 0 else reference) * (boss.get("easyRate") or 1)
    ascent = calculated.get("ascent_const", 0)
    ascent = 0 if ascent == 1 else ascent
    if ascent and rate:
        cycles = (
            0.4
            if boss["name"] == "lucid" and boss["difficulty"] == "Hard"
            else min(3, math.ceil(20 / rate / 5.667))
        )
        rate *= 1 + 3 * ascent / cycles - ascent
    return curve, rate


def _api_boss_cuts(user, calculated, *, minutes, view, include_quests, sacred_bonus):
    """Adapt current API cards; their rates already include boss corrections.

    New responses no longer expose the splines or defense constants needed by
    the older client port. Never try to reconstruct those from a displayed score.
    """
    options = calculated.get("bossCutsOpts") or {}
    if not isinstance(options, dict):
        raise ValueError("Invalid API boss settings")
    timer = options.get("bossTime", 20)
    if timer != minutes or sacred_bonus is not None:
        raise ValueError("Saved API boss estimates cannot be recalculated with different boss settings")
    data = catalog()
    metadata = {}
    for boss in data["bosses"]:
        for name in (boss["boss"], boss["name"], NAMES.get(boss["name"], "")):
            metadata[(name.casefold(), boss["difficulty"])] = boss
    level = int(float(user["stat"]["level"]))
    result = {
        "available": True, "source": "maplescouter_api", "region": "gms", "server": _server(user),
        "snapshot": None, "minutes": timer, "view": view, "bosses": [],
    }
    seen = set()
    for row in calculated["bossCuts"]:
        name, difficulty = row["boss"], row["difficulty"]
        if not isinstance(name, str) or not name or difficulty not in {
            "Easy", "Normal", "Hard", "Chaos", "Extreme", "Destiny", "Champion",
        }:
            raise ValueError("Unsupported API boss identity")
        if (name.casefold(), difficulty) in seen:
            raise ValueError("Duplicate API boss estimate")
        seen.add((name.casefold(), difficulty))
        rate, score = row["clearRate"], row["bossStat"]
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in (rate, score)):
            raise ValueError("Invalid API boss estimate")
        party, limit = row["isPartyBoss"], row["isPartyLimit"]
        if type(party) is not bool or type(limit) is not int or limit < 1:
            raise ValueError("Invalid API boss party size")
        if not include_quests and difficulty in {"Destiny", "Champion"}:
            continue
        relevant = not (rate / limit > 10 or rate < 0.85 / limit) if party else 0.15 <= rate <= 10
        if view == "relevant" and not relevant:
            continue
        boss = metadata.get((name.casefold(), difficulty))
        entry = boss["entry_level"] if boss else None
        category = data["labels"].get(row.get("analytics"))
        can_enter = (entry is None or level >= entry) and category != "Can't Enter"
        category = (category or data["labels"][classify(rate, party, limit)]) if can_enter else "Can't Enter"
        if boss:
            identifier = f"{boss['name']}_{difficulty.lower()}"
            icon = f"boss_{difficulty.lower()}_{boss['name']}.png"
            title = NAMES.get(boss["name"], name)
        else:
            # Keep new bosses usable before the bundled portrait catalog is
            # updated. Their API percentages need no local damage model.
            identifier = "api_" + hashlib.sha256((name + "|" + difficulty).encode()).hexdigest()[:16]
            title, icon = _api_only(name, difficulty)
        result["bosses"].append({
            "id": identifier, "boss": title, "difficulty": difficulty, "icon": icon,
            "percent": rate * 100, "display_percent": display_percent(rate, party), "category": category,
            "reference": "party" if party else "solo", "party_limit": limit, "boss_hexa_score": score,
            "can_enter": can_enter, "entry_level": entry, "relevant": relevant,
            "thresholds": [{"percent": point, "category": data["labels"][label]}
                           for point, label in thresholds(party, limit)],
        })
    return result


def calculate(user, calculated, *, minutes=20, view="all", include_quests=True, sacred_bonus=None):
    """Calculate the website's manual-input boss cards from damage and metadata.

    Current API responses contain precomputed boss cards. Older responses use
    the archived damage/spline port. No network calls are made. `view=all`
    retains bosses hidden by the manual page's relevance filter.
    """
    _validate_calculate_args(user, minutes, view)
    if not isinstance(calculated, dict):
        raise ValueError("Invalid boss-calculation data")
    if calculated.get("bossCuts"):
        if not isinstance(calculated["bossCuts"], list):
            raise ValueError("Invalid API boss estimates")
        return _api_boss_cuts(user, calculated, minutes=minutes, view=view,
                             include_quests=include_quests, sacred_bonus=sacred_bonus)
    if _server(user) != "reboot":
        # The client port's metadata and potion correction were only checked on Reboot.
        return {"available": False, "source": "maplescouter_client_port", "region": "gms",
                "server": _server(user), "minutes": minutes, "view": view, "bosses": [],
                "reason": "Boss estimates for Interactive worlds need a current MapleScouter result. Calculate again."}
    result = {
        "source": "maplescouter_client_port",
        "region": "gms",
        "server": _server(user),
        "snapshot": catalog()["inspected"],
        "minutes": minutes,
        "view": view,
        "bosses": [],
    }
    damage300, damage380 = (calculated[f"calculatedHexaDamage_{defense}"] for defense in (300, 380))
    if damage300 <= 0 or damage380 <= 0:
        result.update(available=False, reason="The calculator has no usable HEXA damage for this profile")
        return result
    result["available"] = True
    level = int(float(user["stat"]["level"]))
    arcane, sacred = _arcane_and_sacred(user)
    correction = potion_factor(
        user["stat"]["myClass"], calculated["specEfficiency"], calculated["elixir"], minutes
    )
    bonus = bool(user["doping"].get("authenticDmg")) if sacred_bonus is None else sacred_bonus
    defense_ratio = (
        damage300 / calculated["ignoreDefConst_300"] * calculated["ignoreDefConst_380"] / damage380
        if bonus
        else 1
    )
    for boss in catalog()["bosses"]:
        if not include_quests and boss["difficulty"] in {"Destiny", "Champion"}:
            continue
        adjusted, force_level, force_arcane, force_sacred = _boss_adjusted_damage(
            boss, damage300, damage380, calculated, bonus, defense_ratio, correction, arcane, sacred, level
        )
        curve, rate = _boss_rate(boss, adjusted, calculated)
        party = bool(boss.get("partyBossCut"))
        limit = boss.get("partyLimit") or 6
        relevant = not (rate / limit > 10 or rate < 0.85 / limit) if party else 0.15 <= rate <= 10
        if view == "relevant" and not relevant:
            continue
        can_enter = level >= boss["entry_level"]
        category = classify(rate, party, limit, can_enter)
        result["bosses"].append(
            {
                "id": f"{boss['name']}_{boss['difficulty'].lower()}",
                "boss": NAMES.get(boss["name"], boss["name"]),
                "difficulty": boss["difficulty"],
                "icon": f"boss_{boss['difficulty'].lower()}_{boss['name']}.png",
                "percent": rate * 100,
                "display_percent": display_percent(rate, party),
                "category": catalog()["labels"][category],
                "reference": "party" if party else "solo",
                "party_limit": limit,
                "boss_hexa_score": score_from_damage(curve, adjusted),
                "can_enter": can_enter,
                "entry_level": boss["entry_level"],
                "relevant": relevant,
                "multipliers": {
                    "level": force_level,
                    "arcane": force_arcane,
                    "sacred": force_sacred,
                    "potion_duration": correction,
                },
                "thresholds": [
                    {"percent": threshold, "category": catalog()["labels"][label]}
                    for threshold, label in thresholds(party, limit)
                ],
            }
        )
    return result


# The saved runs of a calculation; each keeps its own boss estimates.
RUNS = ("simulations", "swap_runs", "hyper_runs", "hexa_stat_runs")


def _named_runs(record):
    """Saved runs keep the API's name for a boss added later, as saved calculations do: rename them too."""
    renamed = {}
    for bucket in RUNS:
        runs = record.get(bucket)
        if not isinstance(runs, list):
            continue
        named = []
        for run in runs:
            cuts = run.get("boss_cuts") if isinstance(run, dict) else None
            shown = _named(cuts) if isinstance(cuts, dict) else cuts
            named.append(run if shown is cuts else {**run, "boss_cuts": shown})
        if any(a is not b for a, b in zip(named, runs, strict=True)):
            renamed[bucket] = named
    return {**record, **renamed} if renamed else record


def with_boss_cuts(record: dict[str, Any]) -> dict[str, Any]:
    """Add boss cards to legacy history, and English names to bosses added later, in it and its saved runs."""
    return _named_runs(_with_boss_cuts(record))


def _with_boss_cuts(record: dict[str, Any]) -> dict[str, Any]:
    """Add boss cards to legacy history using that record's exact saved inputs.

    Preserve successful estimates and their catalog snapshot. Retry failed
    estimates locally so a saved failure doesn't survive a compatibility fix.
    An unavailable estimate must never discard a successful score or order.
    """
    saved = record.get("boss_cuts")
    if isinstance(saved, dict) and saved.get("available") is not False:
        named = _named(saved)
        return record if named is saved else {**record, "boss_cuts": named}
    try:
        user, calculated = record["input"], record["damage"]["calculatedData"]
    except (KeyError, ValueError, TypeError, ArithmeticError, OSError):
        cuts = {
            "available": False,
            "reason": "This saved result lacks supported boss-calculation data. Calculate again to refresh it.",
            "bosses": [],
        }
    else:
        try:
            cuts = calculate(user, calculated)
        except (KeyError, ValueError, TypeError, ArithmeticError, OSError) as exc:
            cuts = {
                "available": False,
                "reason": "Boss estimates could not be calculated from MapleScouter's returned data. Your HEXA score and upgrade order are saved.",
                "bosses": [],
                # Keep diagnostics in exported results without exposing inputs
                # or claiming that repeating the request will fix a port error.
                "error": {"type": type(exc).__name__},
            }
            if isinstance(exc, KeyError) and exc.args and isinstance(exc.args[0], str):
                cuts["error"]["field"] = exc.args[0]
    return {**record, "boss_cuts": cuts}
