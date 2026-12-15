import copy
import json
import threading
from pathlib import Path

import pytest

from scouter import client, service, simulator

CASE = json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))["cases"][0]


def baseline():
    return {
        "id": "original",
        "input": copy.deepcopy(CASE["user"]),
        "damage": {"calculatedData": copy.deepcopy(CASE["calculated"])},
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"bossDmg": "nan"},
        {"atkPer": True},
        {"finalDmg": -100},
        {"finalDmg": 76},
        {"ignoreGuard": 100},
        {"genesis": False},
        {"mainStat": 1.5},
        {"atk": {}},
        None,
    ],
)
def test_invalid_scenarios_rejected(changes):
    with pytest.raises(ValueError):
        simulator.validate(changes)


def test_canonical_changes_preserve_losses_and_strip_zeros():
    assert simulator.validate({"bossDmg": "10.00", "atk": "-20", "mainStat": "", "criDmg": 0}) == {
        "bossDmg": "10",
        "atk": "-20",
    }


def test_body_preserves_absolute_settings_and_original_data():
    user = baseline()["input"]
    user["special"].update(restraintRing="6", continuosRing="4", destiny2ndSkill=True)
    user["linkSkill"].update(ark="3", thief="9")
    user["doping"]["noblessBoss"] = True
    original = copy.deepcopy(user)
    body = simulator.body(user, {"bossDmg": "10", "atkPer": "-5"})
    sim = body["simulator"]
    assert sim["restraintRing"] == "6" and sim["contiRing"] == "4"
    assert sim["linkSimul"] == user["linkSkill"] and sim["dopingSimul"] == user["doping"]
    assert sim["destiny2ndSkill"] is True
    assert sim["masteryCore1"] == user["hexa"]["masteryCore1"]
    assert sim["bossDmg"] == "10" and sim["atkPer"] == "-5"
    sim["dopingSimul"]["noblessBoss"] = False
    assert user == original


def test_fd_comparison_uses_damage_not_score_ratio():
    record = baseline()
    after = copy.deepcopy(record["damage"]["calculatedData"])
    for defense in (300, 380):
        after[f"calculatedHexaDamage_{defense}"] *= 1.1
        after[f"boss{defense}_hexaStat"] += 2000
    result = simulator.comparison(record, after)
    assert result["scores"]["380"]["fd_percent"] == pytest.approx(10)
    assert result["scores"]["380"]["after"] - result["scores"]["380"]["before"] == 2000
    assert len(result["boss_cuts"]["bosses"]) == 55


def test_unusable_api_damage_rejected():
    record = baseline()
    after = copy.deepcopy(record["damage"]["calculatedData"])
    after["calculatedHexaDamage_380"] = float("nan")
    with pytest.raises(ValueError, match="no usable"):
        simulator.comparison(record, after)


def test_simulation_saves_under_original_record_without_overwriting_live_inputs(monkeypatch):
    record = baseline()
    original = copy.deepcopy(record)
    data = {"overrides": {"stat.level": "300"}, "history": [record, {"id": "newer"}]}
    monkeypatch.setattr(service.profiles, "load", lambda _: copy.deepcopy(data))
    writes = []
    monkeypatch.setattr(service.profiles, "write", lambda identifier, value: writes.append(value))
    monkeypatch.setattr(client, "simulate", lambda payload, event: CASE["calculated"])
    monkeypatch.setattr(service, "_job", {"active": True})
    service._run_simulation(
        "test",
        original,
        {"bossDmg": "10"},
        simulator.body(original["input"], {"bossDmg": "10"}),
        threading.Event(),
    )
    assert service.state()["status"] == "complete"
    saved = writes[0]
    assert saved["overrides"] == data["overrides"] and saved["history"][1] == data["history"][1]
    assert saved["history"][0]["input"] == original["input"]
    assert saved["history"][0]["damage"] == original["damage"]
    assert saved["history"][0]["simulations"][0]["changes"] == {"bossDmg": "10"}
    assert saved["history"][0]["simulations"][0]["baseline_id"] == "original"
    assert "simulations" not in original


def test_cancelled_simulation_does_not_save(monkeypatch):
    record = baseline()
    event = threading.Event()
    event.set()
    monkeypatch.setattr(client, "simulate", lambda payload, event: CASE["calculated"])
    monkeypatch.setattr(service, "_job", {"active": True})

    def forbidden(*args):
        raise AssertionError("Cancelled simulation was saved")

    monkeypatch.setattr(service.profiles, "write", forbidden)
    service._run_simulation("test", record, {}, simulator.body(record["input"], {}), event)
    assert service.state()["status"] == "stopped"
    assert service.state()["active"] is False


def test_active_calculation_blocks_simulation(monkeypatch):
    monkeypatch.setattr(service, "_job", {"active": True})
    with pytest.raises(ValueError, match="already running"):
        service.start_simulation("test", {"result_id": "original", "changes": {}})


def _case_user():
    return copy.deepcopy(json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))
                         ["cases"][0]["user"])


def test_body_applies_settings_to_the_inputs_and_simulator_selections():
    user = _case_user()
    user["special"]["restraintRing"] = "2"
    user["doping"]["urus"] = False
    settings = {"special.restraintRing": "4", "special.continuosRing": 4, "stat.arcaneForce": "1000",
                "stat.level": "280", "doping.urus": True, "doping.nobless.0": "10"}
    body = simulator.body(user, {}, settings)
    assert body["simulator"]["restraintRing"] == "4" and body["simulator"]["contiRing"] == "4"
    assert body["userStat"]["special"]["restraintRing"] == "4"
    if "seedRing" in user:
        assert body["userStat"]["seedRing"]["restraintRing"]["level"] == "4"
    assert body["userStat"]["stat"]["arcaneForce"] == "1000" and body["userStat"]["stat"]["level"] == "280"
    assert body["simulator"]["dopingSimul"]["urus"] is True and body["userStat"]["doping"]["nobless"][0] == "10"
    # The saved inputs are never changed.
    assert user["special"]["restraintRing"] == "2" and user["doping"]["urus"] is False


def test_hexa_levels_change_in_the_inputs_and_the_simulator_selections():
    user = _case_user()
    user["hexa"].update(skillCore1="20", masteryCore1="10")
    user["huntSkill"].update(erdaShower="1", solJanus="1")
    changed = {"hexa.skillCore1": "30", "huntSkill.erdaShower": 25, "huntSkill.solJanus": "30"}
    body = simulator.body(user, {}, changed)
    sim, sent = body["simulator"], body["userStat"]
    assert (sim["skillCore1"], sim["masteryCore1"], sim["erda"], sim["solJanus"]) == ("30", "10", "25", "30")
    assert (sent["hexa"]["skillCore1"], sent["huntSkill"]["erdaShower"]) == ("30", "25")
    assert user["hexa"]["skillCore1"] == "20"
    assert simulator.clean_settings({"hexa.skillCore1": "20"}, user) == {}


def test_stat_potion_follows_its_amount_in_a_scenario():
    user = _case_user()
    user["doping"]["stat"], user["doping"]["statPotion"] = "0", True
    assert simulator.body(user, {}, {"stat.level": "280"})["userStat"]["doping"]["statPotion"] is False
    assert simulator.body(user, {}, {"doping.stat": "30"})["userStat"]["doping"]["statPotion"] is True


def test_settings_are_validated_and_only_changes_are_kept():
    user = _case_user()
    assert simulator.clean_settings({"stat.level": user["stat"]["level"]}, user) == {}
    assert simulator.clean_settings({"special.restraintRing": "3.0"}, user) == {"special.restraintRing": "3"}
    for bad, message in (({"special.restraintRing": "9"}, "0 to 6"), ({"stat.level": "0"}, "1 to 300"),
                         ({"stat.dmg": "5"}, "Unsupported"), ({"doping.urus": "yes"}, "on or off"),
                         ({"doping.nobless.0": "16"}, "0 to 15"), ({"hexa.skillCore1": "31"}, "0 to 30"),
                         ({"hexa.hexaStat": "3"}, "Unsupported"), ({"stat.arcaneForce": "1.5"}, "whole number"),
                         # No known range, and the potion flag follows its amount.
                         ({"doping.criDmgRing": "3"}, "Unsupported"), ({"doping.statPotion": True}, "Unsupported")):
        with pytest.raises(ValueError, match=message):
            simulator.clean_settings(bad, user)
    settings = simulator.settings_of(user)
    assert {"stat.level", "stat.arcaneForce", "stat.authenticForce", "special.restraintRing",
            "special.continuosRing", "doping.urus", "doping.nobless.0"} <= set(settings)
    assert not any(p.startswith(("stat.dmg", "hexa.hexaStat", "linkSkill.")) for p in settings)


def test_simulation_saves_its_settings(monkeypatch):
    record = baseline()
    record["input"]["stat"]["arcaneForce"] = "1200"
    monkeypatch.setattr(service, "_job", {"active": False})
    monkeypatch.setattr(service.profiles, "load", lambda _: {"history": [copy.deepcopy(record)]})
    started = {}
    monkeypatch.setattr(service, "_start_simulation",
                        lambda *args, **kwargs: started.update(args=args, kwargs=kwargs) or {})
    service.start_simulation("x", {"result_id": "original", "changes": {},
                                   "settings": {"stat.arcaneForce": "1320", "stat.level": record["input"]["stat"]["level"]}})
    assert started["args"][4] == {"settings": {"stat.arcaneForce": "1320"}}
    assert started["kwargs"]["scenario"] == {"settings": {"stat.arcaneForce": "1320"}}


def test_deleting_a_saved_simulation_keeps_the_others_and_the_calculation(monkeypatch):
    record = {"id": "original", "input": {"stat": {"level": "285"}}, "simulations": [{"id": "a"}, {"id": "b"}],
              "swap_runs": [{"id": "s"}]}
    data = {"history": [record, {"id": "newer"}]}
    monkeypatch.setattr(service.profiles, "load", lambda _: copy.deepcopy(data))
    writes = []
    monkeypatch.setattr(service.profiles, "write", lambda identifier, value: writes.append(value))
    service.delete_simulation("x", "original", "a")
    saved = writes[0]["history"]
    assert saved[0]["simulations"] == [{"id": "b"}]
    assert saved[0]["swap_runs"] == [{"id": "s"}] and saved[0]["input"] == record["input"]
    assert saved[1] == {"id": "newer"}
    for missing in (("original", "a-typo"), ("gone", "b")):
        with pytest.raises(ValueError, match="Saved simulation not found"):
            service.delete_simulation("x", *missing)
