"""Hyper stats tab data, Legion stats included: defaults, saved settings and the no-network suggestion."""

from hyperstats import optimizer
from scouter import checks, profiles


def stored(settings):
    """Settings as saved per character; a blank crit rate means "use the scanned value"."""
    cleaned = optimizer.clean({**settings, "crit_rate": 100})
    crit = settings.get("crit_rate")
    if crit is not None:
        crit = optimizer.clean({"keep": [], "crit_rate": crit})["crit_rate"]
    return {
        "levels": cleaned["levels"],
        "keep": sorted(cleaned["keep"]),
        "defense": cleaned["defense"],
        "crit_rate": crit,
        "legion": {**cleaned["legion"], "lock": sorted(cleaned["legion"]["lock"])},
    }


def evaluate(info, baseline, settings):
    scanned = optimizer.number(baseline["input"]["stat"].get("critical"))
    crit = scanned if settings.get("crit_rate") is None else settings["crit_rate"]
    calculated = baseline["damage"]["calculatedData"]
    result = optimizer.optimize(info, baseline["input"], calculated, {**settings, "crit_rate": crit})
    return {**result, "scanned_crit_rate": scanned}


def payload(identifier):
    data = profiles.load(identifier)
    info = data["class_info"]
    return {
        "stats": optimizer.table()["stats"],
        "costs": optimizer.table()["costs"],
        "legion_stats": optimizer.legion_table()["stats"],
        "legion_max_points": optimizer.legion_table()["max_points"],
        "keep": optimizer.default_keep(info),
        "archer": info["name"] in optimizer.ARCHERS,
        "blocked": optimizer.blocked(info),
        "settings": data.get("hyper_stats"),
    }


def parse(request, info=None):
    """(result id, normalized settings) from a suggestion or verify request body. `info` is unused:
    hyper messages don't depend on the class; it's accepted so both tabs parse alike."""
    if not isinstance(request, dict) or set(request) != {"result_id", "settings"} or not isinstance(
        request["settings"], dict
    ):
        raise ValueError("Choose a saved calculation and enter your hyper stats")
    return request["result_id"], stored(request["settings"])


def apply(info, user, result):
    """Scouter input with a suggestion's stats in place of the current ones."""
    current, suggested = (
        optimizer.merged(side["levels"], side.get("legion", {}).get("levels", {}))
        for side in (result["current"], result["suggested"])
    )
    return optimizer.apply(info, user, current, suggested)


def optimize(identifier, request):
    """The suggestion for one saved calculation; valid settings are kept for the character."""
    return checks.suggest(identifier, request, "hyper_stats", parse, evaluate)
