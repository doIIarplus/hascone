"""Custom (unranked) characters, Scouter level sync, world-derived Reboot and the Liberated toggle."""

import copy
from unittest.mock import Mock

import pytest
from test_app import ID, client, get, post  # noqa: F401  (client is a fixture)
from test_scouter_boss_cuts import FIXTURE, api_calculated

from bossing import tracker
from flaming import characters
from scouter import boss_cuts, profiles

CUSTOM = {"name": "Unranked", "class": "Shadower", "level": 285, "world_id": 19}


@pytest.fixture
def offline(monkeypatch):
    lookup = Mock(side_effect=AssertionError("Custom characters must never ask Nexon"))
    monkeypatch.setattr(characters.requests, "get", lookup)
    return lookup


def test_custom_character_is_saved_without_nexon(client, offline):
    result = post(client, "/api/characters/custom", CUSTOM)
    assert result.status_code == 200, result.json
    saved = characters.load(result.json["id"])
    assert saved["custom"] is True
    assert (saved["name"], saved["class"], saved["level"], saved["world_id"]) == ("Unranked", "Shadower", 285, 19)
    assert not characters.portrait_path(saved["id"]).exists()
    # Same case-insensitive duplicate rule as ranked characters.
    assert post(client, "/api/characters/custom", {**CUSTOM, "name": "UNRANKED"}).json["id"] == saved["id"]
    offline.assert_not_called()


def test_custom_lethe_can_be_added(client, offline):
    assert {"key": "Lethe", "label": "Lethe"} in get(client, "/api/classes").json["classes"]
    result = post(client, "/api/characters/custom", {**CUSTOM, "class": "Lethe"})
    assert result.status_code == 200, result.json
    assert characters.load(result.json["id"])["class"] == "Lethe"
    info = profiles.load(result.json["id"])["class_info"]
    assert (info["key"], info["main"], info["sub"]) == ("레테", "INT", "LUK")
    offline.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [{"class": "NotAClass"}, {"class": None}, {"level": 0}, {"level": 301}, {"level": "285"}, {"level": True},
     {"world_id": 999}, {"world_id": None}, {"name": "x"}, {"name": "Bad Name"}],
)
def test_custom_character_rejects_invalid_fields(client, offline, change):
    assert post(client, "/api/characters/custom", {**CUSTOM, **change}).status_code == 400


def test_class_list_only_offers_classes_every_tool_supports(client):
    classes = get(client, "/api/classes").json["classes"]
    assert {"key": "Shadower", "label": profiles.class_info("Shadower")["name"]} in classes
    for row in classes:
        profiles.class_info(row["key"])  # Raises for a class MapleScouter can't calculate.
    assert [c["label"].casefold() for c in classes] == sorted(c["label"].casefold() for c in classes)


def test_custom_characters_never_refresh_or_look_up_their_world(client, offline):
    characters.write({**characters.load(ID), "world_id": 45})  # Only the custom character is under test.
    identifier = post(client, "/api/characters/custom", CUSTOM).json["id"]
    result = post(client, f"/api/characters/{identifier}/portrait")
    assert result.status_code == 400 and "Custom" in result.json["error"]
    assert characters.lookup_world(identifier)["world_id"] == 19
    assert get(client, "/api/bossing").status_code == 200
    offline.assert_not_called()


def test_summary_marks_custom_characters(client, offline):
    identifier = post(client, "/api/characters/custom", CUSTOM).json["id"]
    rows = {r["id"]: r for r in get(client, "/api/summary").json["profiles"]}
    assert rows[identifier]["custom"] is True and rows[ID]["custom"] is False


def test_profile_level_seeds_scouter_and_scouter_edits_update_profile(client, offline):
    identifier = post(client, "/api/characters/custom", CUSTOM).json["id"]
    assert profiles.snapshot(identifier)["values"]["stat"]["level"] == "285"
    profiles.save_inputs(identifier, {"revision": 0, "changes": {"stat.level": "286"}})
    assert characters.load(identifier)["level"] == 286
    profiles.save_scan(identifier, {"stat.level": {"value": "287", "confidence": 0.99}}, [], profiles.now())
    assert characters.load(identifier)["level"] == 287
    assert profiles.snapshot(identifier)["values"]["stat"]["level"] == "287"


def test_scanned_level_updates_ranked_profiles_too(client):
    profiles.save_scan(ID, {"stat.level": {"value": "279"}}, [], profiles.now())
    assert characters.load(ID)["level"] == 279


@pytest.mark.parametrize("world_id,reboot", [(45, True), (70, True), (1, False), (19, False), (None, True)])
def test_reboot_follows_the_characters_world(client, world_id, reboot):
    characters.write({**characters.load(ID), "world_id": world_id})
    assert profiles.effective(profiles.load(ID))["special"]["isReboot"] is reboot


def test_bossing_world_choice_overrides_nexon_world_for_reboot(client):
    characters.write({**characters.load(ID), "world_id": 45})
    tracker.configure(ID, world="Bera")
    assert profiles.effective(profiles.load(ID))["special"]["isReboot"] is False


def test_reboot_cannot_be_edited_but_liberated_can(client):
    with pytest.raises(ValueError):
        profiles.save_inputs(ID, {"revision": 0, "changes": {"special.isReboot": False}})
    assert profiles.effective(profiles.load(ID))["special"]["genesis"] is True
    profiles.save_inputs(ID, {"revision": 0, "changes": {"special.genesis": False}})
    assert profiles.effective(profiles.load(ID))["special"]["genesis"] is False
    with pytest.raises(ValueError, match="checkbox"):
        profiles.save_inputs(ID, {"revision": 1, "changes": {"special.genesis": "false"}})


def test_boss_cuts_accept_interactive_and_report_the_server():
    case = FIXTURE["cases"][0]
    user = copy.deepcopy(case["user"])
    assert boss_cuts.calculate(user, api_calculated(case))["server"] == "reboot"
    user["special"]["isReboot"] = False
    result = boss_cuts.calculate(user, api_calculated(case))
    assert result["available"] and result["server"] == "interactive" and len(result["bosses"]) == 55
    user["isGMS"] = False
    with pytest.raises(ValueError, match="GMS"):
        boss_cuts.calculate(user, api_calculated(case))


@pytest.mark.parametrize("world_id,reboot", [(901, True), (902, False)])
def test_challenger_worlds_are_offered_and_follow_their_server(client, offline, world_id, reboot):
    worlds = {w["id"]: w for w in get(client, "/api/worlds").json["worlds"]}
    assert worlds[901] == {"id": 901, "name": "Challenger (Heroic)", "heroic": True}
    assert worlds[902] == {"id": 902, "name": "Challenger (Interactive)", "heroic": False}
    identifier = post(client, "/api/characters/custom", {**CUSTOM, "world_id": world_id}).json["id"]
    data = profiles.load(identifier)
    assert data["character"]["world"] == worlds[world_id]["name"]
    assert profiles.effective(data)["special"]["isReboot"] is reboot


def test_unreadable_bossing_file_does_not_break_scouter(client):
    characters.write({**characters.load(ID), "world_id": 1})
    tracker.PATH.write_text("{not json", encoding="utf-8")
    data = profiles.load(ID)
    assert data["character"]["world"] == "Bera"
    assert profiles.effective(data)["special"]["isReboot"] is False


def test_unknown_world_is_reported_and_assumes_reboot(client):
    characters.write({**characters.load(ID), "world_id": 30})  # A world Hascone doesn't list.
    snapshot = profiles.snapshot(ID)
    assert snapshot["character"]["world"] is None
    assert snapshot["values"]["special"]["isReboot"] is True


def test_legacy_boss_port_stays_reboot_only():
    case = FIXTURE["cases"][0]
    user = copy.deepcopy(case["user"])
    user["special"]["isReboot"] = False
    result = boss_cuts.calculate(user, case["calculated"])
    assert result["available"] is False and result["server"] == "interactive" and not result["bosses"]


def test_refresh_keeps_a_newer_scouter_level(client, monkeypatch):
    import io

    from PIL import Image

    sprite = io.BytesIO()
    Image.new("RGBA", (96, 96), (255, 0, 0, 255)).save(sprite, "PNG")
    profiles.save_scan(ID, {"stat.level": {"value": "293"}}, [], profiles.now())
    ranking = Mock()
    ranking.json.return_value = {"ranks": [{"characterName": characters.load(ID)["name"], "jobName": "Ren",
                                            "level": 291, "characterImgURL": "https://msavatar1.nexon.net/Character/new.png"}]}
    monkeypatch.setattr(characters.requests, "get", Mock(side_effect=[ranking, Mock(content=sprite.getvalue())]))
    assert post(client, f"/api/characters/{ID}/portrait").status_code == 200
    assert characters.load(ID)["level"] == 293


def test_fractional_scouter_level_is_rejected(client):
    with pytest.raises(ValueError, match="whole number"):
        profiles.save_inputs(ID, {"revision": 0, "changes": {"stat.level": "285.5"}})


def test_gear_preview_ignores_a_level_change(client):
    import app as application

    before = application._preview_stamp(ID, True)
    characters.set_level(ID, 299)
    assert application._preview_stamp(ID, True) == before
    characters.write({**characters.load(ID), "equipment": {"hat": {"name": "Changed"}}})
    assert application._preview_stamp(ID, True) != before
