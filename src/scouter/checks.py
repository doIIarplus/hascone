"""Shared plumbing for the no-network optimizer tabs (Hyper stats, HEXA Stat).

Each tab parses a request into (result id, settings), scores the settings against one saved
calculation, and keeps the settings for the character so the tab reopens where the user left it.
"""

import itertools

from scouter import profiles

# Arrival order of suggestion requests. next() on itertools.count is atomic under the GIL.
_arrivals = itertools.count()
# (character, profile key) -> arrival number of the newest request whose settings were saved.
_saved = {}


def record(data, result_id):
    found = next((r for r in data["history"] if r["id"] == result_id), None)
    if found is None or "input" not in found or "damage" not in found:
        raise ValueError("Choose an existing saved calculation")
    return found


def suggest(identifier, request, key, parse, evaluate):
    """Score a tab's settings and keep them under `key` in the character's profile.

    Settings are saved only once they score without error, so a rejected request changes nothing.
    Previews overlap while the user types; a request that finishes after a newer one has already
    saved leaves the newer settings in place. `save: false` scores settings that aren't the character's own,
    such as those of an earlier check being looked at.
    """
    save = True
    if isinstance(request, dict) and "save" in request:
        save = request["save"]
        if not isinstance(save, bool):
            raise ValueError("save must be true or false")
        request = {k: v for k, v in request.items() if k != "save"}
    arrival = next(_arrivals)
    data = profiles.load(identifier)
    result_id, settings = parse(request, data["class_info"])
    result = evaluate(data["class_info"], record(data, result_id), settings)
    if not save:
        return result
    with profiles.lock:
        if _saved.get((identifier, key), -1) < arrival:
            _saved[(identifier, key)] = arrival
            fresh = profiles.load(identifier)
            if fresh.get(key) != settings:
                fresh[key] = settings
                profiles.write(identifier, fresh)
    return result
