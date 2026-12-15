"""Scouter inputs the form can switch between: each saved calculation's, and the user's current ones.

Every calculation holds the inputs it was made with, so each is a saved version. Inputs that were never
calculated aren't saved as versions. There is one current set, which is simply whatever the form holds; only
while a calculation's inputs are loaded over it is it put aside, as the draft, so it can be gone back to.
Changing the loaded inputs makes those the current set, and drops the draft (see `profiles.save_inputs`).
"""

import copy

from scouter import profiles

# The version id that stands for the current inputs.
CURRENT = "current"


def _paths(data):
    """Every input a version sets. MapleScouter's own derived records (power, rings) follow from these."""
    return {
        path: value
        for path, value in profiles.flatten(profiles.defaults(data["class_info"])).items()
        if path not in profiles.FIXED and not path.startswith(("power.", "seedRing."))
    }


def _calculated(record, paths):
    """The inputs a calculation was made with; one saved before an input existed gets that input's default."""
    used = profiles.flatten(record["input"])
    return {path: used.get(path, default) for path, default in paths.items()}


def _digest(data, inputs):
    """Tells sets of inputs apart by what they would calculate, so versions compare across app updates."""
    values = profiles.effective({**data, "inputs": inputs})
    # Calculating sets this from the potion's amount (see `profiles.payload`).
    values["doping"]["statPotion"] = float(values["doping"]["stat"] or 0) > 0
    return profiles.fingerprint(values)


def _loaded(data, paths):
    """The calculation whose inputs the form holds, or None. Of several, the one picked, else the newest."""
    current = _digest(data, data["inputs"])
    same = [
        record["id"]
        for record in data["history"]
        if "input" in record and _digest(data, _calculated(record, paths)) == current
    ]
    return data["loaded_version"] if data.get("loaded_version") in same else (same or [None])[-1]


def status(data):
    """For the page: the calculation whose inputs the form holds, if any, and whether there are current
    inputs besides the calculations' own. The calculations themselves are in the profile's history."""
    loaded = _loaded(data, _paths(data))
    return {
        "loaded": loaded,
        "current": loaded is None or "draft_inputs" in data,
    }


def _fill(data, inputs):
    """Replace the inputs in the form with these."""
    paths, before = _paths(data), data["inputs"]
    data["revision"] += 1
    # The draft only holds what had been set, so what it leaves out goes back to its default.
    data["inputs"] = {
        **{path: value for path, value in before.items() if path not in paths},
        **copy.deepcopy(inputs),
    }
    # As with typed edits, a scan reading still on its way must not land on top of these.
    for path in {*before, *data["inputs"]}:
        if path not in before or path not in data["inputs"] or before[path] != data["inputs"][path]:
            data["scanned"].pop(path, None)
            data.setdefault("manual_versions", {})[path] = data["revision"]


def _put_back(data):
    """The current inputs, put aside earlier, back in the form."""
    _fill(data, data.pop("draft_inputs"))
    data.pop("loaded_version", None)


def calculated(data, record):
    """A calculation was just saved. Its inputs aren't uncalculated any more, even if put aside meanwhile."""
    data.pop("loaded_version", None)  # the Inputs page shows this result's inputs now
    if "draft_inputs" in data:
        inputs = _calculated(record, _paths(data))
        if _digest(data, inputs) == _digest(data, data["draft_inputs"]):
            del data["draft_inputs"]


def forget(data, identifier):
    """A calculation is about to be deleted. If the form holds its inputs, any put aside for it come back."""
    if "draft_inputs" in data and _loaded(data, _paths(data)) == identifier:
        _put_back(data)


def restore(identifier, body):
    """Put a version's inputs, or the current ones again, in the form.

    The character's own level isn't changed: an earlier version is for looking back, not a level reading."""
    if not isinstance(body, dict) or set(body) != {"revision", "version"}:
        raise ValueError("Choose saved inputs")
    with profiles.lock:
        data = profiles.load(identifier)
        if body["revision"] != data["revision"]:
            raise profiles.RevisionConflict("Scouter inputs changed. Refresh before loading saved inputs.")
        if body["version"] == CURRENT:
            if "draft_inputs" not in data:
                raise ValueError("The current inputs are already in the form")
            _put_back(data)
        else:
            record = next((r for r in data["history"] if r["id"] == body["version"] and "input" in r), None)
            if record is None:
                raise ValueError("Those saved inputs no longer exist")
            paths = _paths(data)
            if _loaded(data, paths) is None:
                data["draft_inputs"] = copy.deepcopy(data["inputs"])
            _fill(data, _calculated(record, paths))
            data["loaded_version"] = record["id"]
        profiles.write(identifier, data)
    return profiles.snapshot(identifier)
