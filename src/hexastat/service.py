"""HEXA Stat tab data: the class's stat table, saved cores and the no-network suggestion."""

from hexastat import optimizer
from scouter import checks, profiles


def payload(identifier):
    data = profiles.load(identifier)
    info = data["class_info"]
    table = optimizer.table()
    return {
        "stats": optimizer.class_stats(info),
        "units": table["units"],
        "max_level": table["max_level"],
        "max_points": table["max_points"],
        "max_cores": table["max_cores"],
        "max_additional_uses": table["max_additional_uses"],
        "pinned": sorted(optimizer.pinned(info)),
        "note": optimizer.note(info),
        "settings": data.get("hexa_stat"),
    }


def parse(request, info=None):
    """(result id, normalized settings) from a suggestion or verify request body."""
    if not isinstance(request, dict) or set(request) != {"result_id", "settings"} or not isinstance(
        request["settings"], dict
    ):
        raise ValueError("Choose a saved calculation and enter your HEXA Stat cores")
    return request["result_id"], optimizer.clean(request["settings"], info)


def evaluate(info, baseline, settings):
    return optimizer.optimize(info, baseline["input"], baseline["damage"]["calculatedData"], settings)


def apply(info, user, result):
    """Scouter input with a suggestion's HEXA stats in place of the current ones."""
    return optimizer.apply(info, user, result["current"], result["suggested"])


def optimize(identifier, request):
    """The suggestion for one saved calculation; valid cores are kept for the character."""
    return checks.suggest(identifier, request, "hexa_stat", parse, evaluate)
