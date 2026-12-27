import json
import threading

import pytest

from scouter import client, profiles, service


@pytest.fixture
def store(tmp_path, monkeypatch):
    from flaming import characters

    monkeypatch.setattr(characters, "PROFILE_DIR", tmp_path / "characters")
    characters.PROFILE_DIR.mkdir()
    (characters.PROFILE_DIR / "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json").write_text(
        json.dumps({"name": "Example", "class": "Shadower"})
    )
    monkeypatch.setattr(profiles, "DIRECTORY", tmp_path / "scouter")
    from bossing import tracker

    monkeypatch.setattr(tracker, "PATH", tmp_path / "bossing.json")
    return "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def test_blank_profile_does_not_submit_synthetic_stats(store):
    data = profiles.load(store)
    values = profiles.effective(data)
    assert values["stat"]["mainStatBase"] is None
    assert values["hexa"]["skillCore1"] is None
    assert values["special"]["genesis"] is True
    with pytest.raises(ValueError, match="missing inputs"):
        profiles.payload(data)


def test_history_roundtrips_unicode_on_windows(store):
    data = profiles.load(store)
    data["history"] = [{"label": "\uac15\ud654 \u2605 \u2192"}]
    profiles.write(store, data)
    assert profiles.load(store)["history"] == data["history"]


def test_scans_and_manual_edits_replace_the_same_values(store):
    profiles.save_inputs(
        store, {"revision": 0, "changes": {"special.restraintRing": "4", "stat.mainStatBase": "8000"}}
    )
    profiles.save_scan(
        store, {"stat.mainStatBase": {"value": "6731", "confidence": 0.99}}, [], profiles.now()
    )
    data = profiles.snapshot(store)
    assert data["values"]["stat"]["mainStatBase"] == "6731"
    assert data["values"]["special"]["restraintRing"] == "4"
    assert "overrides" not in data
    profiles.save_inputs(store, {"revision": 2, "changes": {"stat.mainStatBase": "9000"}})
    assert profiles.snapshot(store)["values"]["stat"]["mainStatBase"] == "9000"
    assert "stat.mainStatBase" not in profiles.snapshot(store)["scanned"]
    profiles.save_scan(
        store, {"stat.mainStatBase": {"value": "7000", "confidence": 0.99}}, [], profiles.now()
    )
    assert profiles.snapshot(store)["values"]["stat"]["mainStatBase"] == "7000"


def test_scan_records_when_each_field_was_read(store, monkeypatch):
    # The page compares these with when an unsaved edit was typed, so a newer scan wins.
    import time

    profiles.save_inputs(store, {"revision": 0, "changes": {"stat.bossDmg": "512"}})
    before = int(time.time() * 1000)
    profiles.save_scan(store, {"stat.bossDmg": {"value": "532.00", "confidence": 0.99}}, [], profiles.now())
    times = profiles.snapshot(store)["scan_times"]
    assert set(times) == {"stat.bossDmg"} and before <= times["stat.bossDmg"] <= int(time.time() * 1000)
    first = times["stat.bossDmg"]
    profiles.save_scan(store, {"stat.critical": {"value": "100", "confidence": 0.99}}, [], profiles.now())
    times = profiles.snapshot(store)["scan_times"]
    assert times["stat.bossDmg"] == first and times["stat.critical"] >= first


def test_partial_scan_leaves_unread_fields_and_reports_errors(store):
    profiles.save_inputs(store, {"revision": 0, "changes": {"stat.critical": "100", "linkSkill.thief": "3"}})
    profiles.save_scan(
        store,
        {"linkSkill.thief": {"value": "9", "confidence": 0.99}},
        ["Critical rate unreadable"],
        profiles.now(),
    )
    data = profiles.snapshot(store)
    assert data["values"]["stat"]["critical"] == "100"
    assert data["values"]["linkSkill"]["thief"] == "9"
    assert data["scan"]["errors"] == ["Critical rate unreadable"]
    assert "stat.critical" not in data["scanned"]


def test_existing_profile_migrates_without_changing_displayed_values_or_history(store):
    old = {
        "version": 1,
        "scanned": {"stat.mainStatBase": {"value": "6731", "confidence": 0.99}},
        "overrides": {"stat.mainStatBase": "8000", "special.restraintRing": "4"},
        "revision": 7,
        "scan": None,
        "history": [{"id": "old", "input": {"untouched": True}}],
    }
    profiles.write(store, old)
    migrated = profiles.load(store)
    assert migrated["version"] == 2
    assert "overrides" not in migrated
    assert profiles.effective(migrated)["stat"]["mainStatBase"] == "8000"
    assert migrated["history"] == old["history"]
    profiles.save_scan(
        store, {"stat.mainStatBase": {"value": "7000", "confidence": 0.99}}, [], profiles.now()
    )
    disk = json.loads((profiles.DIRECTORY / f"{store}.json").read_text(encoding="utf-8"))
    assert disk["inputs"]["stat.mainStatBase"] == "7000"
    assert disk["inputs"]["special.restraintRing"] == "4"
    assert "overrides" not in disk
    assert disk["history"] == old["history"]


def test_manual_patch_does_not_replace_other_inputs(store):
    profiles.save_inputs(
        store, {"revision": 0, "changes": {"stat.mainStatBase": "6731", "special.restraintRing": "4"}}
    )
    profiles.save_inputs(store, {"revision": 1, "changes": {"stat.mainStatBase": None}})
    data = profiles.snapshot(store)
    assert data["values"]["stat"]["mainStatBase"] is None
    assert data["values"]["special"]["restraintRing"] == "4"


@pytest.mark.parametrize(
    "path,value",
    [
        ("special.isReboot", False),
        ("stat.myClass", "Hero"),
        ("stat.weaponAtk", "nan"),
        ("hexa.skillCore1", "31"),
        ("hexa.skillCore1", "1.5"),
        ("stat.ignoreDef", "100"),
        ("stat.level", "301"),
        ("special.combat", "true"),
        ("power.atk", 10),
    ],
)
def test_rejects_invalid_inputs(store, path, value):
    with pytest.raises(ValueError):
        profiles.save_inputs(store, {"revision": 0, "changes": {path: value}})


def test_revision_prevents_overwriting_new_scan(store):
    profiles.save_scan(store, {}, [], profiles.now())
    with pytest.raises(ValueError, match="changed"):
        profiles.save_inputs(store, {"revision": 0, "changes": {}})


def test_unknown_character_and_traversal_rejected(store):
    with pytest.raises(ValueError):
        profiles.load("../outside")
    with pytest.raises(ValueError):
        profiles.load("missing")


def test_api_build_does_not_mutate_input(store):
    data = profiles.load(store)
    user = profiles.effective(data)
    for path, value in profiles.flatten(user).items():
        if value is None:
            profiles.assign(user, path, "0")
    body = client.optimizer_body(user, {"specEfficiency": {}, "hexaUsed": [1, 20], "mercedesBuildType": 1})
    assert body["myHexa"]["hexaSkill_used"]["sole_ErdaPrice"] == 20
    assert "hexaSkill" not in user["hexa"]
    assert body["merType"] == 1


def test_cancelled_request_does_not_submit(monkeypatch):
    event = threading.Event()
    event.set()
    monkeypatch.setattr(client, "_headers", {"not-a-real-key": "test"})
    monkeypatch.setattr(client, "_headers_at", 0)

    def forbidden(*args, **kwargs):
        raise AssertionError("Network called after cancel")

    monkeypatch.setattr(client.requests, "get", forbidden)
    with pytest.raises(ValueError, match="cancelled"):
        client.calculate({}, event, lambda _: None)


def test_result_keeps_exact_input_even_if_profile_changes(store, monkeypatch):
    def calc(user, cancel, progress):
        profiles.save_inputs(store, {"revision": 0, "changes": {"special.restraintRing": "4"}})
        return {
            "damage": {"calculatedData": {"boss380_hexaStat": 123}},
            "order": None,
            "order_error": "unavailable",
        }

    monkeypatch.setattr(client, "calculate", calc)
    service._run(store, {"original": "input"}, "original-digest", threading.Event())
    data = profiles.load(store)
    assert data["history"][0]["input"] == {"original": "input"}
    assert data["inputs"]["special.restraintRing"] == "4"
    assert data["history"][0]["order_error"] == "unavailable"


def test_result_keeps_the_weapon_worn_for_its_stats(store, monkeypatch):
    from itemswap import service as swap_service

    monkeypatch.setattr(swap_service, "_gear", lambda _: {"equipment": {"weapon": {"name": "Genesis Lapis"}}})
    monkeypatch.setattr(client, "calculate", lambda user, cancel, progress: {"damage": {"calculatedData": {}}})
    service._run(store, {"original": "input"}, "digest", threading.Event())
    assert profiles.load(store)["history"][0]["weapon"] == "Genesis Lapis"


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_optimizer_preserves_completed_hexa_stat_count(store, count):
    profiles.save_inputs(store, {"revision": 0, "changes": {"hexa.hexaStat": str(count)}})
    user = profiles.effective(profiles.load(store))
    for path, value in profiles.flatten(user).items():
        if value is None:
            profiles.assign(user, path, "0")
    body = client.optimizer_body(user, {"specEfficiency": {}, "hexaUsed": [1, 20]})
    assert body["myHexa"]["hexaStat"] == count
    assert body["myHexa"]["hexaStat_opened"] is (count > 0)
    assert user["hexa"]["hexaStat"] == count
    assert "hexaStat_opened" not in user["hexa"]


@pytest.mark.parametrize("value", ["4", "1.5"])
def test_invalid_hexa_stat_count_rejected(store, value):
    with pytest.raises(ValueError):
        profiles.save_inputs(store, {"revision": 0, "changes": {"hexa.hexaStat": value}})


def test_website_inputs_are_sufficient_without_hidden_api_fields(store):
    data = profiles.load(store)
    paths = profiles.input_paths(data["class_info"])
    assert "stat.ssubStatBase" in paths  # Shadower's second secondary stat.
    assert "hexa.hexaStat" in paths  # Explicit manual input for completed cores.
    assert not paths.intersection(
        {"stat.weaponAtk", "stat.ssubStat_ability", "stat.normalDmg"}
    )
    inputs: dict[str, str | None] = dict.fromkeys(paths, "0")
    data["inputs"] = inputs
    data["inputs"]["stat.level"] = "285"
    # Old editor allowed clearing these internal fields. No visible input can repair them.
    data["inputs"].update({"stat.weaponAtk": None, "stat.ssubStat_ability": None})
    user = profiles.payload(data)
    assert all(value is not None for value in profiles.flatten(user).values())
    assert user["stat"]["weaponAtk"] == "0"
    assert data["inputs"]["stat.weaponAtk"] is None  # Saved data is not destroyed.
    # The stat potion's only control is its amount; an older saved flag cannot disagree.
    data["inputs"].update({"doping.statPotion": False, "doping.stat": "30"})
    assert profiles.payload(data)["doping"]["statPotion"] is True
    data["inputs"].update({"doping.statPotion": True, "doping.stat": "0"})
    assert profiles.payload(data)["doping"]["statPotion"] is False
    data["inputs"]["stat.critical"] = None
    with pytest.raises(ValueError, match="stat.critical"):
        profiles.payload(data)


@pytest.mark.parametrize("name", ["Hero", "Shadower", "Demon Avenger", "Zero", "Mihile", "Kaiser"])
def test_required_inputs_follow_website_class_conditions(name):
    info = profiles.class_info(name)
    paths = profiles.input_paths(info)
    assert ("stat.ssubStatBase" in paths) == bool(info["sub2"])
    assert ("stat.classForce" in paths) == (name == "Zero")
    assert ("special.epiSoul" in paths) == (name == "Demon Avenger")
    assert ("linkSkill.mihile" in paths) == (name == "Mihile")
    assert ("linkSkill.kaiser" in paths) == (name == "Kaiser")
    assert "linkSkill.hayato" not in paths
    assert "special.ringOfSum" not in paths


def test_scouter_settings_cookie_roundtrip_and_validation(tmp_path, monkeypatch):
    from scouter import settings

    monkeypatch.setattr(settings, "PATH", tmp_path / "scouter_settings.json")
    assert settings.read() == {"cookie": ""}
    settings.save("cf_clearance=abc; __cfwaitingroom=xyz")
    assert settings.read() == {"cookie": "cf_clearance=abc; __cfwaitingroom=xyz"}
    settings.save("  ")
    assert settings.read() == {"cookie": ""}
    with pytest.raises(ValueError, match="8192"):
        settings.save("x" * 8193)


def test_post_sends_saved_cookie(tmp_path, monkeypatch):
    from scouter import settings

    monkeypatch.setattr(settings, "PATH", tmp_path / "scouter_settings.json")
    settings.save("__cfwaitingroom=abc")

    captured = {}

    class Response:
        status_code = 201
        headers = {}

        def json(self):
            return {"ok": True}

    def post(url, json=None, headers=None, timeout=None, allow_redirects=False):
        captured.update(headers)
        return Response()

    monkeypatch.setattr(client.requests, "post", post)
    client._post("/api/calc/gms/dmg", {"userStat": {}}, {"api-key": "k"}, threading.Event())
    assert captured["cookie"] == "__cfwaitingroom=abc"
    assert captured["api-key"] == "k"


def test_post_without_saved_cookie_sends_no_cookie_header(tmp_path, monkeypatch):
    from scouter import settings

    monkeypatch.setattr(settings, "PATH", tmp_path / "scouter_settings.json")
    settings.save("")

    captured = {}

    class Response:
        status_code = 201
        headers = {}

        def json(self):
            return {"ok": True}

    monkeypatch.setattr(client.requests, "post", lambda url, json=None, headers=None, timeout=None, allow_redirects=False: captured.update(headers) or Response())
    client._post("/api/calc/gms/dmg", {"userStat": {}}, {"api-key": "k"}, threading.Event())
    assert "cookie" not in captured


def test_released_hexa_cores_have_clean_english_names():
    import re

    from utils.payload_data import read_payload_json

    problems = []
    for row in read_payload_json("src/scouter/data/classes.json"):
        for key, core in row["cores"].items():
            name = core.get("english_title", "")
            # A released core (one with a picture) shows this name on the HEXA tab.
            if core["url"] and (not name or name != name.strip() or "?" in name
                                or re.search(r"[가-힣]", name) or "  " in name):
                problems.append((row["name"], key, name))
    assert problems == []


def test_hexa_cores_use_gms_names():
    cores = profiles.class_info("Bishop")["cores"]
    assert cores["reinCore1"]["english_title"] == "Benediction"
    assert cores["reinCore2"]["english_title"] == "Angel of Balance"
    assert cores["skillCore3"]["english_title"] == "Vow of Angels"
    # Korean titles group these skills differently from their old translations.
    corsair = profiles.class_info("Corsair")["cores"]
    assert corsair["masteryCore2"]["english_title"] == "Broadside VI/Tempest Bombardment VI"
    assert corsair["masteryCore3"]["english_title"] == "Brain Scrambler VI/Eight-Legs Easton VI"


def test_every_class_names_its_third_skill_core():
    from utils.payload_data import read_payload_json

    names = {row["name"]: row["cores"]["skillCore3"]["english_title"]
             for row in read_payload_json("src/scouter/data/classes.json")}
    assert [name for name, title in names.items() if not title or title == "Skill 3"] == []
    assert len(set(names.values())) == len(names)


@pytest.mark.parametrize("added,replaced", [
    ({}, True),
    ({"name": "Before cubing"}, False),
    ({"hexa_orders": {"sol_erda": {"order": {}}}}, False),
    *[({bucket: [{"id": "run"}]}, False) for bucket in ("simulations", "swap_runs", "hyper_runs", "hexa_stat_runs")],
    ({"simulations": []}, True),  # Every saved run deleted: nothing left to keep.
])
def test_same_inputs_again_replace_the_latest_result_unless_something_was_added_to_it(
        store, monkeypatch, added, replaced):
    monkeypatch.setattr(client, "calculate", lambda user, cancel, progress: {"damage": {"calculatedData": {}}})
    service._run(store, {"original": "input"}, "older-inputs", threading.Event())
    service._run(store, {"original": "input"}, "same-inputs", threading.Event())
    data = profiles.load(store)
    data["history"][-1].update(added)
    profiles.write(store, data)
    first, latest = [r["id"] for r in data["history"]]
    service._run(store, {"original": "input"}, "same-inputs", threading.Event())
    history = profiles.load(store)["history"]
    # A result for other inputs is never replaced.
    assert history[0]["id"] == first
    if replaced:
        assert [r["fingerprint"] for r in history] == ["older-inputs", "same-inputs"]
        assert history[-1]["id"] != latest
    else:
        assert [r["id"] for r in history[:2]] == [first, latest] and len(history) == 3
    assert service.state()["result_id"] == history[-1]["id"]


def test_every_kind_of_saved_run_is_known_to_renaming_and_replacement(monkeypatch):
    from scouter import boss_cuts

    deleted = []
    monkeypatch.setattr(service, "_delete_run", lambda identifier, record, run, bucket, missing: deleted.append(bucket))
    for delete in (service.delete_simulation, service.delete_swap_run, service.delete_hyper_run,
                   service.delete_hexa_stat_run):
        delete("character", "record", "run")
    assert sorted(deleted) == sorted(boss_cuts.RUNS)


@pytest.mark.parametrize("new_order,replaced", [(None, False), ({"class_hexa": []}, True)])
def test_a_failed_upgrade_order_never_replaces_a_working_one(store, monkeypatch, new_order, replaced):
    orders = iter([{"class_hexa": []}, new_order])
    monkeypatch.setattr(client, "calculate", lambda user, cancel, progress: {
        "damage": {"calculatedData": {}}, "order": next(orders), "order_error": None})
    service._run(store, {"original": "input"}, "same-inputs", threading.Event())
    first = profiles.load(store)["history"][-1]["id"]
    service._run(store, {"original": "input"}, "same-inputs", threading.Event())
    history = profiles.load(store)["history"]
    if replaced:
        assert len(history) == 1 and history[0]["id"] != first
    else:
        # Kept: the earlier result's upgrade order stays available beside the new score.
        assert [r["id"] for r in history][0] == first and len(history) == 2
        assert history[0]["order"] == {"class_hexa": []}
