"""Validated stat-change scenarios against immutable, saved API inputs."""

import copy
import math

from scouter.boss_cuts import with_boss_cuts
from scouter.profiles import HEXA_INPUTS, SEED_RINGS, flatten
from utils.payload_data import read_payload_json


def fields():
    return read_payload_json("src/scouter/data/simulator.json")["fields"]


def validate(changes):
    if not isinstance(changes, dict):
        raise ValueError("Enter stat changes as an object")
    allowed = {f["key"]: f for f in fields()}
    cleaned = {}
    for key, value in changes.items():
        if key not in allowed:
            raise ValueError(f"Unsupported simulator field: {key}")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError(f"{allowed[key]['label']} must be a number")
        try:
            number = float(value) if value != "" else 0.0
        except ValueError as exc:
            raise ValueError(f"{allowed[key]['label']} must be a number") from exc
        f = allowed[key]
        if not math.isfinite(number) or not f["min"] <= number <= f["max"]:
            raise ValueError(f"{f['label']} must be between {f['min']} and {f['max']}")
        if f["step"] == 1 and not number.is_integer():
            raise ValueError(f"{f['label']} must be a whole number")
        if number:
            cleaned[key] = format(number, ".12g")
    return cleaned


# Saved inputs a scenario may replace, as whole numbers in (min, max). Every on/off buff may change too, and the
# buff amounts DOPING_RANGES names (by key prefix).
SETTINGS = {
    "stat.level": (1, 300),
    "stat.arcaneForce": (0, 100000),
    "stat.authenticForce": (0, 100000),
    "special.restraintRing": (0, 6),
    "special.continuosRing": (0, 6),
    "special.weaponRing": (0, 6),
    "special.ringOfSum": (0, 6),
    "special.riskTaker": (0, 6),
    **{f"hexa.{key}": (0, 30) for key in HEXA_INPUTS},
    "huntSkill.erdaShower": (0, 30),
    "huntSkill.solJanus": (0, 30),
}
DOPING_RANGES = {"stat": (0, 30), "nobless": (0, 15), "champion": (0, 5)}
# Follows the stat potion amount, as in the saved calculation, so it is not a setting of its own.
DERIVED = {"doping.statPotion"}


def _set(user, path, value):
    *parents, last = path.split(".")
    target = user
    for part in parents:
        target = target[int(part)] if isinstance(target, list) else target[part]
    if isinstance(target, list):
        target[int(last)] = value
    else:
        target[last] = value


def _range(path):
    if path in SETTINGS:
        return SETTINGS[path]
    key = path.split(".")[1] if path.startswith("doping.") else ""
    return next((r for prefix, r in DOPING_RANGES.items() if key.startswith(prefix)), None)


def settings_of(user):
    """The saved values a scenario may replace: level, Arcane/Sacred Force, ring and HEXA skills, every on/off
    buff and the buff amounts with a known range."""
    values = flatten(user)
    return {p: v for p, v in values.items() if p in SETTINGS or (
        p.startswith("doping.") and p not in DERIVED and (isinstance(v, bool) or _range(p) is not None))}


def clean_settings(settings, user):
    """Validated settings that differ from the saved inputs, as {input path: value}."""
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("Send character settings as an object")
    saved, cleaned = settings_of(user), {}
    for path, value in settings.items():
        if path not in saved:
            raise ValueError(f"Unsupported character setting: {path}")
        if isinstance(saved[path], bool):
            if type(value) is not bool:
                raise ValueError(f"{path} must be on or off")
        else:
            low, high = _range(path)
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path} must be a number") from exc
            if isinstance(value, bool) or not number.is_integer() or not low <= number <= high:
                raise ValueError(f"{path} must be a whole number from {low} to {high}")
            value = str(int(number))
            if float(saved[path] or 0) == number:
                continue
        if value != saved[path]:
            cleaned[path] = value
    return cleaned


def apply_settings(user, settings):
    """A copy of the saved inputs with `settings` (already cleaned) in place, and the values that follow them kept
    in step as `profiles.payload` does for a saved calculation."""
    user = copy.deepcopy(user)
    for path, value in (settings or {}).items():
        _set(user, path, value)
    for source, target in SEED_RINGS.items():
        if f"special.{source}" in (settings or {}) and target in (user.get("seedRing") or {}):
            user["seedRing"][target]["level"] = user["special"][source]
    if "stat" in (user.get("doping") or {}):
        user["doping"]["statPotion"] = float(user["doping"]["stat"] or 0) > 0
    return user


def body(user, changes, settings=None):
    """`settings` ({input path: value}, see `clean_settings`) replaces saved inputs first: level, Arcane/Sacred
    Force, ring and HEXA skill levels and buffs. Both the inputs and the Simulator selections copied from them change."""
    user = apply_settings(user, clean_settings(settings, user))
    sim = read_payload_json("src/scouter/data/simulator.json")["defaults"]
    # These fields are absolute selections, not deltas. Preserve rings, links,
    # buffs, liberation state, and HEXA levels so only what was requested changes.
    for key in sim:
        if key in user["hexa"]:
            sim[key] = str(user["hexa"][key])
    sim["dopingSimul"] = copy.deepcopy(user["doping"])
    sim["linkSimul"] = copy.deepcopy(user["linkSkill"])
    for target, source in {
        "genesis": "genesis",
        "destiny2ndSkill": "destiny2ndSkill",
        "restraintRing": "restraintRing",
        "weaponRing": "weaponRing",
        "ringofSum": "ringOfSum",
        "contiRing": "continuosRing",
        "riskTaker": "riskTaker",
    }.items():
        sim[target] = user["special"][source]
    sim["solJanus"] = user["huntSkill"]["solJanus"]
    sim["erda"] = user["huntSkill"]["erdaShower"]
    sim.update(validate(changes))
    return {"userStat": user, "simulator": sim}


def comparison(baseline, calculated, user=None):
    """`user` replaces the saved inputs for the boss estimates (a scenario that changes level or force)."""
    before = baseline["damage"]["calculatedData"]
    scores = {}
    for defense in (300, 380):
        key = f"calculatedHexaDamage_{defense}"
        if not all(
            isinstance(v, (int, float)) and math.isfinite(v) and v > 0
            for v in (before.get(key), calculated.get(key))
        ):
            raise ValueError("Scouter returned no usable HEXA damage for this scenario")
        scores[str(defense)] = {
            "fd_percent": (calculated[key] / before[key] - 1) * 100,
            "before": before[f"boss{defense}_hexaStat"],
            "after": calculated[f"boss{defense}_hexaStat"],
        }
    boss = with_boss_cuts({"input": user or baseline["input"], "damage": {"calculatedData": calculated}})["boss_cuts"]
    return {"scores": scores, "boss_cuts": boss}
