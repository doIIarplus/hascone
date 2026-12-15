import json
import threading

import pytest
from test_app import ID, client, post  # noqa: F401  (client is a fixture)
from test_scouter_profiles import store  # noqa: F401  (store is a fixture)

from scouter import client as scouter_client
from scouter import input_versions, profiles, service


@pytest.fixture
def ready(store, monkeypatch):  # noqa: F811
    """A character whose inputs are complete, and whose calculations score one more each time."""
    info = profiles.load(store)["class_info"]
    save(store, **{path: "1" for path in profiles.input_paths(info)})
    scores = iter(range(100, 200))
    monkeypatch.setattr(
        scouter_client,
        "calculate",
        lambda *_: {"damage": {"calculatedData": {"boss380_hexaStat": next(scores)}}, "order": None, "order_error": ""},
    )
    return store


def save(identifier, **changes):
    changes = {path.replace("__", "."): value for path, value in changes.items()}
    return profiles.save_inputs(identifier, {"revision": profiles.load(identifier)["revision"], "changes": changes})


def calculate(identifier):
    data = profiles.load(identifier)
    service._run(identifier, profiles.payload(data), profiles.fingerprint(profiles.effective(data)), threading.Event())


def versions(identifier):
    """What the page lists: the calculations that hold their inputs, newest first, and what is in the form."""
    found = profiles.snapshot(identifier)
    saved = [
        {"id": record["id"], "hexa": record["damage"]["calculatedData"]["boss380_hexaStat"]}
        for record in reversed(found["history"])
        if "settings" in record
    ]
    return {**found["input_versions"], "saved": saved}


def restore(identifier, version):
    return input_versions.restore(identifier, {"revision": profiles.load(identifier)["revision"], "version": version})


def test_only_calculations_are_saved_and_the_current_inputs_are_one_entry(ready):
    assert versions(ready) == {"loaded": None, "current": True, "saved": []}
    calculate(ready)
    first = profiles.load(ready)["history"][0]["id"]
    assert versions(ready)["loaded"] == first and not versions(ready)["current"]
    for value in ("2000", "3000", "4000"):
        save(ready, stat__mainStatBase=value)
        assert versions(ready)["loaded"] is None and versions(ready)["current"]
    assert [v["hexa"] for v in versions(ready)["saved"]] == [100]
    # Calculating turns the current inputs into a saved version, with nothing left over.
    calculate(ready)
    found = versions(ready)
    assert [v["hexa"] for v in found["saved"]] == [101, 100]
    assert found["loaded"] == found["saved"][0]["id"] and not found["current"]


def test_loading_a_version_puts_back_every_input_it_was_calculated_with(ready):
    save(ready, stat__mainStatBase="1500", doping__stat="30", special__restraintRing="4", special__genesis=False)
    calculate(ready)
    before = profiles.payload(profiles.load(ready))
    save(ready, stat__mainStatBase="2000", doping__stat="0", special__restraintRing="1", special__genesis=True)
    calculate(ready)
    old = versions(ready)["saved"][1]["id"]
    restored = restore(ready, old)
    assert profiles.payload(profiles.load(ready)) == before
    assert restored["values"]["stat"]["mainStatBase"] == "1500"
    assert restored["input_versions"]["loaded"] == old


def test_current_inputs_come_back_exactly_after_looking_at_saved_ones(ready):
    save(ready, special__riskTaker="4")
    calculate(ready)
    save(ready, stat__mainStatBase="2000")
    calculate(ready)
    data = profiles.load(ready)
    del data["inputs"]["special.riskTaker"]  # never set, so it counts as its default
    data["inputs"]["stat.mainStatBase"] = "7777"
    profiles.write(ready, data)
    for version in versions(ready)["saved"]:
        found = restore(ready, version["id"])
        assert found["input_versions"]["current"] and found["values"]["special"]["riskTaker"] == "4"
        assert "draft_inputs" not in found
    back = restore(ready, "current")
    assert back["values"] == profiles.effective(data) and profiles.load(ready)["inputs"] == data["inputs"]
    assert back["input_versions"]["loaded"] is None


@pytest.mark.parametrize("scan", [False, True])
def test_changing_loaded_inputs_makes_them_the_current_ones(ready, scan):
    calculate(ready)
    saved = versions(ready)["saved"][0]["id"]
    save(ready, stat__mainStatBase="7777")
    restore(ready, saved)
    if scan:
        profiles.save_scan(ready, {"stat.mainStatBase": {"value": "8888", "confidence": 1}}, [], profiles.now())
    else:
        save(ready, stat__mainStatBase="8888")
    assert versions(ready)["loaded"] is None and len(versions(ready)["saved"]) == 1
    # The saved version is untouched, and the first option now holds the change, not what was typed before it.
    assert restore(ready, saved)["values"]["stat"]["mainStatBase"] == "1"
    assert restore(ready, "current")["values"]["stat"]["mainStatBase"] == "8888"
    # Once calculated, no uncalculated inputs are left behind.
    calculate(ready)
    assert not versions(ready)["current"]


def test_of_two_calculations_with_the_same_inputs_the_picked_one_shows(ready):
    calculate(ready)
    data = profiles.load(ready)
    data["history"][0]["name"] = "Named"  # so calculating again adds a result
    profiles.write(ready, data)
    calculate(ready)
    newest, oldest = (v["id"] for v in versions(ready)["saved"])
    assert versions(ready)["loaded"] == newest
    assert restore(ready, oldest)["input_versions"]["loaded"] == oldest
    service.delete_result(ready, oldest)
    assert versions(ready)["loaded"] == newest


def test_deleting_a_calculation_deletes_its_saved_inputs_but_not_the_ones_in_the_form(ready):
    calculate(ready)
    service.delete_result(ready, versions(ready)["loaded"])
    assert versions(ready) == {"loaded": None, "current": True, "saved": []}
    assert profiles.snapshot(ready)["values"]["stat"]["mainStatBase"] == "1"


def test_deleting_the_loaded_calculation_brings_back_the_inputs_put_aside(ready):
    calculate(ready)
    save(ready, stat__mainStatBase="2000")
    calculate(ready)
    save(ready, stat__mainStatBase="7777")
    newest, oldest = (v["id"] for v in versions(ready)["saved"])
    # Deleting one that isn't in the form leaves both the form and what was put aside alone.
    restore(ready, oldest)
    service.delete_result(ready, newest)
    assert versions(ready)["loaded"] == oldest and versions(ready)["current"]
    service.delete_result(ready, oldest)
    assert profiles.snapshot(ready)["values"]["stat"]["mainStatBase"] == "7777"
    assert versions(ready) == {"loaded": None, "current": True, "saved": []}


def test_inputs_put_aside_while_they_are_being_calculated_are_not_left_as_uncalculated(ready):
    calculate(ready)
    first = versions(ready)["saved"][0]["id"]
    save(ready, stat__mainStatBase="7777", doping__stat="30")
    data = profiles.load(ready)
    user, digest = profiles.payload(data), profiles.fingerprint(profiles.effective(data))
    restore(ready, first)
    service._run(ready, user, digest, threading.Event())
    assert versions(ready)["loaded"] == first and not versions(ready)["current"]
    # Something else put aside is kept.
    save(ready, stat__mainStatBase="8888")
    restore(ready, first)
    service._run(ready, user, digest, threading.Event())
    assert restore(ready, "current")["values"]["stat"]["mainStatBase"] == "8888"


@pytest.mark.parametrize("scan", [False, True])
def test_entering_the_value_already_there_keeps_what_was_put_aside(ready, scan):
    calculate(ready)
    save(ready, stat__mainStatBase="7777")
    restore(ready, versions(ready)["saved"][0]["id"])
    if scan:
        profiles.save_scan(ready, {"stat.mainStatBase": {"value": "1", "confidence": 1}}, [], profiles.now())
    else:
        save(ready, stat__mainStatBase="1")
    assert restore(ready, "current")["values"]["stat"]["mainStatBase"] == "7777"


def test_a_calculation_from_before_an_input_existed_loads_its_default(ready):
    calculate(ready)
    data = profiles.load(ready)
    del data["history"][0]["input"]["doping"]["bossDmgRing"]
    data["inputs"]["doping.bossDmgRing"] = "4"
    profiles.write(ready, data)
    assert restore(ready, data["history"][0]["id"])["values"]["doping"]["bossDmgRing"] == "0"


def test_a_scan_reading_in_flight_sees_the_loaded_inputs_as_newer(ready):
    calculate(ready)
    profiles.save_scan(ready, {"stat.mainStatBase": {"value": "6000", "confidence": 1}}, [], profiles.now())
    restore(ready, versions(ready)["saved"][0]["id"])
    data = profiles.load(ready)
    assert "stat.mainStatBase" not in data["scanned"]
    assert data["manual_versions"]["stat.mainStatBase"] == data["revision"]


def test_loading_an_old_version_leaves_the_characters_own_level(ready):
    from flaming import characters

    save(ready, stat__level="200")
    calculate(ready)
    save(ready, stat__level="280")
    assert restore(ready, versions(ready)["saved"][0]["id"])["values"]["stat"]["level"] == "200"
    assert json.loads((characters.PROFILE_DIR / f"{ready}.json").read_text())["level"] == 280


def test_stale_or_unknown_requests_change_nothing(ready):
    calculate(ready)
    before = profiles.load(ready)
    version, revision = before["history"][0]["id"], before["revision"]
    with pytest.raises(profiles.RevisionConflict):
        input_versions.restore(ready, {"revision": revision - 1, "version": version})
    for body in ({"revision": revision, "version": "x"}, {"revision": revision, "version": "current"},
                 {"version": version}, None):
        with pytest.raises(ValueError):
            input_versions.restore(ready, body)
    assert profiles.load(ready) == before


def test_the_route_rejects_unknown_versions(client):  # noqa: F811
    response = post(client, f"/api/scouter/characters/{ID}/inputs/restore", {"revision": 0, "version": "x"})
    assert response.status_code == 400 and "no longer exist" in response.get_data(as_text=True)
