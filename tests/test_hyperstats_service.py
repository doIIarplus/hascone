import copy
import json
from pathlib import Path

import pytest
from test_app import ID, client, delete, get, post  # noqa: F401  (client is a fixture)
from test_hyperstats_legion import board, legion

from hyperstats import optimizer
from scouter import client as scouter_client
from scouter import profiles, service

CASE = json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))["cases"][0]
SPREAD = dict(luk=10, crit_rate=5, crit_damage=10, ied=10, damage=10, boss_damage=10, attack=10)
SHADOWER = profiles.class_info("Shadower")


def settings(**changes):
    levels = {key: SPREAD.get(key, 0) for key in optimizer.stats()}
    return {"levels": levels, "keep": optimizer.default_keep(SHADOWER), "defense": "380", "crit_rate": None,
            **changes}


@pytest.fixture
def saved(client):
    record = {"id": "base", "created": "2026-10-29T00:00:00+00:00", "fingerprint": "x",
              "input": copy.deepcopy(CASE["user"]), "damage": {"calculatedData": copy.deepcopy(CASE["calculated"])}}
    profiles.write(ID, {"version": 2, "scanned": {}, "inputs": {}, "scan": None, "history": [record], "revision": 0})
    return client


def test_payload_has_the_table_defaults_and_no_saved_settings(saved):
    body = get(saved, f"/api/scouter/characters/{ID}/hyper").json
    assert len(body["stats"]) == 17 and body["stats"][0]["label"] == "STR"
    assert body["keep"] == optimizer.default_keep(SHADOWER)
    assert body["archer"] is False and body["blocked"] is None and body["settings"] is None


def test_optimize_uses_the_scanned_crit_rate_and_saves_the_settings(saved):
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "base", "settings": settings()})
    body = response.json
    assert response.status_code == 200 and body["scanned_crit_rate"] == 100
    assert body["budget"] == 1347 and body["fd_percent"]["380"] > 0
    # 100% scanned with level 5 (+5%) is 95% without hyper crit, so level 5 stays.
    assert body["suggested"]["levels"]["crit_rate"] == 5
    stored = profiles.load(ID)["hyper_stats"]
    assert stored["levels"]["luk"] == 10 and stored["crit_rate"] is None and stored["defense"] == "380"
    assert get(saved, f"/api/scouter/characters/{ID}/hyper").json["settings"] == stored


def test_an_entered_crit_rate_overrides_the_scan(saved):
    body = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize",
                {"result_id": "base", "settings": settings(crit_rate=130, keep=[])}).json
    assert body["suggested"]["levels"]["crit_rate"] == 0
    assert profiles.load(ID)["hyper_stats"]["crit_rate"] == 130


@pytest.mark.parametrize("endpoint", ["optimize", "verify"])
@pytest.mark.parametrize(
    "body",
    [[], {"result_id": "base"}, {"result_id": "base", "settings": []}, {"result_id": "base", "settings": {}, "x": 1}],
)
def test_both_endpoints_reject_malformed_requests(saved, endpoint, body):
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/{endpoint}", body)
    assert response.status_code == 400 and "saved calculation" in response.json["error"]


def test_a_request_the_search_rejects_saves_nothing(saved):
    # No scanned Critical Rate and none entered: the search refuses, so the settings aren't kept.
    with profiles.lock:
        data = profiles.load(ID)
        data["history"][0]["input"]["stat"]["critical"] = ""
        profiles.write(ID, data)
    free = settings(keep=[k for k in optimizer.default_keep(SHADOWER) if k != "crit_rate"])
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "base", "settings": free})
    assert response.status_code == 400 and "Critical Rate" in response.json["error"]
    assert "hyper_stats" not in profiles.load(ID)


def test_invalid_settings_are_rejected_and_not_saved(saved):
    bad = settings()
    bad["levels"]["ied"] = 16
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "base", "settings": bad})
    assert response.status_code == 400 and "0 to 15" in response.json["error"]
    assert "hyper_stats" not in profiles.load(ID)
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "gone", "settings": settings()})
    assert response.status_code == 400 and "saved calculation" in response.json["error"]


def test_verify_makes_one_full_calculation_and_saves_the_run(saved, inline, monkeypatch):
    calls = []
    monkeypatch.setattr(scouter_client, "damage",
                        lambda user, event: calls.append(user) or {"calculatedData": copy.deepcopy(CASE["calculated"])})
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/verify", {"result_id": "base", "settings": settings()})
    assert response.status_code == 200 and len(calls) == 1
    run = profiles.load(ID)["history"][0]["hyper_runs"][0]
    suggested = run["suggested"]["levels"]
    assert run["baseline_id"] == "base" and run["settings"]["levels"]["luk"] == 10
    assert run["local_fd_percent"]["380"] > 0 and set(run["scores"]) == {"300", "380"}
    # The call carries the suggested hyper stats in place of the current ones.
    luk = optimizer.value(optimizer.stats()["luk"], suggested["luk"])
    assert calls[0]["stat"]["mainStatAbs"] == format(20000 - 300 + luk, ".12g")
    assert run["changes"]["mainStatAbs"] == calls[0]["stat"]["mainStatAbs"]
    assert service.state()["status"] == "complete"

    assert delete(saved, f"/api/scouter/characters/{ID}/history/base/hyper/{run['id']}").status_code == 200
    assert profiles.load(ID)["history"][0]["hyper_runs"] == []
    assert delete(saved, f"/api/scouter/characters/{ID}/history/base/hyper/{run['id']}").status_code == 400


def test_verifying_again_with_other_inputs_adds_a_check_and_leaves_the_first_alone(saved, inline, monkeypatch):
    monkeypatch.setattr(scouter_client, "damage", lambda *_: {"calculatedData": copy.deepcopy(CASE["calculated"])})
    verify = f"/api/scouter/characters/{ID}/hyper/verify"
    post(saved, verify, {"result_id": "base", "settings": settings()})
    first = copy.deepcopy(profiles.load(ID)["history"][0]["hyper_runs"][0])
    changed = settings()
    changed["levels"]["luk"] = 3
    post(saved, verify, {"result_id": "base", "settings": changed})
    runs = profiles.load(ID)["history"][0]["hyper_runs"]
    assert len(runs) == 2 and runs[0] == first
    assert [r["settings"]["levels"]["luk"] for r in runs] == [10, 3]


def test_verify_refuses_when_already_optimized_or_blocked(saved, inline, monkeypatch):
    monkeypatch.setattr(scouter_client, "damage", lambda *_: pytest.fail("called MapleScouter"))
    best = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize",
                {"result_id": "base", "settings": settings()}).json["suggested"]["levels"]
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/verify",
                    {"result_id": "base", "settings": settings(levels=best)})
    assert response.status_code == 400 and "Already optimized" in response.json["error"]
    over = settings(levels={key: 15 for key in optimizer.stats() if key != "df_tf"})
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/verify", {"result_id": "base", "settings": over})
    assert response.status_code == 400 and "points" in response.json["error"]


def test_scouter_rejecting_the_suggestion_saves_nothing(saved, inline, monkeypatch):
    rejected = {**copy.deepcopy(CASE["calculated"]), "boss380_hexaStat": -6}
    monkeypatch.setattr(scouter_client, "damage", lambda *_: {"calculatedData": rejected})
    post(saved, f"/api/scouter/characters/{ID}/hyper/verify", {"result_id": "base", "settings": settings()})
    assert service.state()["status"] == "error" and "100% critical rate" in service.state()["message"]
    assert "hyper_runs" not in profiles.load(ID)["history"][0]


def test_the_payload_lists_the_legion_board(saved):
    body = get(saved, f"/api/scouter/characters/{ID}/hyper").json
    assert [s["key"] for s in body["legion_stats"]] == list(optimizer.legion_stats())
    assert body["legion_max_points"] == 440


def test_legion_settings_are_saved_and_read_back(saved):
    chosen = settings(keep=[], legion={
        **legion(60, lock=["exp", "crit_damage"], crit_damage=20, exp=5), "restore_keep": True})
    body = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "base", "settings": chosen}).json
    assert body["legion_budget"] == 60 and body["current"]["legion"]["cost"] == 25
    assert body["suggested"]["legion"]["levels"]["crit_damage"] == 20
    stored = get(saved, f"/api/scouter/characters/{ID}/hyper").json["settings"]
    assert stored["legion"] == {**chosen["legion"], "lock": ["crit_damage", "exp"], "restore_keep": True}


def test_settings_saved_before_legion_still_work(saved):
    body = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize",
                {"result_id": "base", "settings": settings()}).json
    assert "legion" not in body["suggested"] and "legion_budget" not in body
    assert profiles.load(ID)["hyper_stats"]["legion"] == {
        "enabled": False, "points": 0, "levels": board(), "lock": [], "restore_keep": False}


def test_an_invalid_board_is_rejected_and_not_saved(saved):
    bad = settings(legion=legion(points=0))
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/optimize", {"result_id": "base", "settings": bad})
    assert response.status_code == 400 and "Legion points" in response.json["error"]
    assert "hyper_stats" not in profiles.load(ID)


def test_verify_sends_and_stores_both_sources(saved, inline, monkeypatch):
    with profiles.lock:
        data = profiles.load(ID)
        data["history"][0]["input"]["stat"]["buffDuration"] = "40"
        profiles.write(ID, data)
    calls = []
    monkeypatch.setattr(scouter_client, "damage",
                        lambda user, event: calls.append(user) or {"calculatedData": copy.deepcopy(CASE["calculated"])})
    chosen = settings(keep=[], legion=legion(60, buff_duration=40, hp=15))
    response = post(saved, f"/api/scouter/characters/{ID}/hyper/verify", {"result_id": "base", "settings": chosen})
    assert response.status_code == 200 and len(calls) == 1
    run = profiles.load(ID)["history"][0]["hyper_runs"][0]
    suggested = run["suggested"]
    assert run["settings"]["legion"]["levels"]["buff_duration"] == 40
    assert run["current"]["legion"] == {"levels": board(buff_duration=40, hp=15), "cost": 55}
    assert suggested["legion"]["cost"] == 60
    boss = optimizer.value(optimizer.stats()["boss_damage"], suggested["levels"]["boss_damage"])
    sent = calls[0]["stat"]
    assert float(sent["bossDmg"]) == 300 - 35 + boss + suggested["legion"]["levels"]["boss_damage"]
    assert float(sent["buffDuration"]) == suggested["legion"]["levels"]["buff_duration"] < 40
    assert run["changes"]["buffDuration"] == sent["buffDuration"]
