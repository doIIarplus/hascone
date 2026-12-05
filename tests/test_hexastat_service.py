import copy
import json
from pathlib import Path

import pytest
from test_app import ID, client, delete, get, post  # noqa: F401  (client is a fixture)

from hexastat import optimizer
from scouter import client as scouter_client
from scouter import profiles, service

CASE = json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))["cases"][0]
CORES = [
    optimizer.make_core(("main_stat", "attack", "crit_damage"), (5, 6, 9)),
    optimizer.make_core(("damage", "ied", "attack"), (7, 7, 6)),
]
URL = f"/api/scouter/characters/{ID}/hexa-stat"


def settings(**changes):
    return {"cores": copy.deepcopy(CORES), "defense": "380", **changes}


@pytest.fixture
def saved(client):
    record = {"id": "base", "created": "2026-12-04T00:00:00+00:00", "fingerprint": "x",
              "input": copy.deepcopy(CASE["user"]), "damage": {"calculatedData": copy.deepcopy(CASE["calculated"])}}
    profiles.write(ID, {"version": 2, "scanned": {}, "inputs": {"hexa.hexaStat": 2}, "scan": None,
                        "history": [record], "revision": 0})
    return client


def test_payload_has_the_table_and_no_saved_cores(saved):
    body = get(saved, URL).json
    assert [s["key"] for s in body["stats"]] == list(optimizer.keys())
    assert body["stats"][-1]["label"] == "Main Stat (LUK)"
    assert body["units"]["main"][-1] == 20 and body["max_points"] == 20 and body["max_cores"] == 3
    assert body["settings"] is None
    assert body["pinned"] == [] and body["note"] is None


def test_optimize_saves_valid_cores(saved):
    response = post(saved, f"{URL}/optimize", {"result_id": "base", "settings": settings()})
    body = response.json
    assert response.status_code == 200 and body["fd_percent"]["380"] > 0
    assert [optimizer.levels(c) for c in body["suggested"]] == [(5, 6, 9), (7, 7, 6)]
    stored = profiles.load(ID)["hexa_stat"]
    assert stored == settings()
    assert get(saved, URL).json["settings"] == stored


@pytest.mark.parametrize("endpoint", ["optimize", "verify"])
@pytest.mark.parametrize(
    "body",
    [[], {"result_id": "base"}, {"result_id": "base", "settings": []}, {"result_id": "base", "settings": {}, "x": 1}],
)
def test_both_endpoints_reject_malformed_requests(saved, endpoint, body):
    response = post(saved, f"{URL}/{endpoint}", body)
    assert response.status_code == 400 and "saved calculation" in response.json["error"]


def test_a_rejected_request_saves_nothing(saved, monkeypatch):
    from hexastat import service as hexa

    def fail(*_):
        raise ValueError("no")

    monkeypatch.setattr(hexa, "evaluate", fail)
    assert post(saved, f"{URL}/optimize", {"result_id": "base", "settings": settings()}).status_code == 400
    assert "hexa_stat" not in profiles.load(ID)


def test_invalid_cores_are_rejected_and_not_saved(saved):
    bad = settings()
    bad["cores"][1]["main"]["stat"] = "main_stat"
    response = post(saved, f"{URL}/optimize", {"result_id": "base", "settings": bad})
    assert response.status_code == 400 and "only one core" in response.json["error"]
    assert "hexa_stat" not in profiles.load(ID)
    response = post(saved, f"{URL}/optimize", {"result_id": "gone", "settings": settings()})
    assert response.status_code == 400 and "saved calculation" in response.json["error"]


def test_verify_makes_one_full_calculation_and_saves_the_run(saved, inline, monkeypatch):
    calls = []
    monkeypatch.setattr(scouter_client, "damage",
                        lambda user, event: calls.append(user) or {"calculatedData": copy.deepcopy(CASE["calculated"])})
    response = post(saved, f"{URL}/verify", {"result_id": "base", "settings": settings()})
    assert response.status_code == 200 and len(calls) == 1
    run = profiles.load(ID)["history"][0]["hexa_stat_runs"][0]
    assert run["baseline_id"] == "base" and run["settings"] == settings()
    assert run["local_fd_percent"]["380"] > 0 and set(run["scores"]) == {"300", "380"}
    expected = optimizer.apply(profiles.class_info("Shadower"), CASE["user"], run["current"], run["suggested"])
    assert calls[0] == expected
    assert run["changes"] and all(calls[0]["stat"][k] == v for k, v in run["changes"].items())
    assert service.state()["status"] == "complete"

    assert delete(saved, f"/api/scouter/characters/{ID}/history/base/hexa-stat/{run['id']}").status_code == 200
    assert profiles.load(ID)["history"][0]["hexa_stat_runs"] == []
    assert delete(saved, f"/api/scouter/characters/{ID}/history/base/hexa-stat/{run['id']}").status_code == 400


def test_verify_refuses_when_already_optimized_or_blocked(saved, inline, monkeypatch):
    monkeypatch.setattr(scouter_client, "damage", lambda *_: pytest.fail("called MapleScouter"))
    best = post(saved, f"{URL}/optimize", {"result_id": "base", "settings": settings()}).json["suggested"]
    response = post(saved, f"{URL}/verify", {"result_id": "base", "settings": settings(cores=best)})
    assert response.status_code == 400 and "Already optimized" in response.json["error"]
    huge = settings(cores=[optimizer.make_core(("boss_damage", "damage", "attack"), (10, 10, 0))])
    with profiles.lock:
        data = profiles.load(ID)
        data["history"][0]["input"]["stat"]["bossDmg"] = "1"
        profiles.write(ID, data)
    response = post(saved, f"{URL}/verify", {"result_id": "base", "settings": huge})
    assert response.status_code == 400 and "scanned bossDmg" in response.json["error"]
