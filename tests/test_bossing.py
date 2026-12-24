import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_app import BASE, ID, client, get  # noqa: F401  (client is a fixture)

import app
from bossing import tracker
from flaming import characters

A, B = "a" * 32, "b" * 32
NOW = datetime(2026, 9, 30, 12, tzinfo=UTC)  # A Wednesday; the week began Thursday Sept 24.


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, "PATH", tmp_path / "bossing.json")


def profile(identifier=A, world_id=45):
    return {"id": identifier, "name": "Example", "class": "Hero", "level": 280, "world_id": world_id}


def test_week_starts_thursday_midnight_utc():
    assert tracker.week_start(NOW) == datetime(2026, 9, 24, tzinfo=UTC)
    assert tracker.week_start(datetime(2026, 10, 1, tzinfo=UTC)) == datetime(2026, 10, 1, tzinfo=UTC)
    assert tracker.week_start(datetime(2026, 9, 30, 23, 59, tzinfo=UTC)) == datetime(2026, 9, 24, tzinfo=UTC)


def test_heroic_worlds_pay_five_times_and_party_splits():
    _, bosses = tracker.catalog()
    lotus = bosses["Hard Lotus"]
    assert tracker.value(lotus, 1, "Kronos") == lotus["mesos"] * 5
    assert tracker.value(lotus, 1, "Bera") == lotus["mesos"]
    assert tracker.value(lotus, 2, "Scania") == lotus["mesos"] // 2
    # Hard Jupiter uses the wiki's value, not MapleHub's transposed digits.
    assert bosses["Hard Jupiter"]["mesos"] * 5 == 5_953_000_000


def test_configure_validates_difficulty_party_and_world():
    tracker.configure(A, world="Bera", bosses={"weekly:Lotus": {"difficulty": "Hard", "party": 2}})
    assert tracker.read()["characters"][A] == {"world": "Bera", "bosses": {"weekly:Lotus": {"difficulty": "Hard", "party": 2}}, "clears": {}}
    with pytest.raises(ValueError, match="Unknown boss"):
        tracker.configure(A, bosses={"weekly:Lotus": {"difficulty": "Chaos"}})
    with pytest.raises(ValueError, match="Unknown boss"):
        tracker.configure(A, bosses={"daily:Lotus": {"difficulty": "Hard"}})
    with pytest.raises(ValueError, match="party of 1 to 2"):
        tracker.configure(A, bosses={"weekly:Lotus": {"difficulty": "Extreme", "party": 3}})
    with pytest.raises(ValueError, match="Kronos"):
        tracker.configure(A, world="Elysium")


def test_only_the_fourteen_most_valuable_weekly_crystals_sell():
    _, bosses = tracker.catalog()
    weekly = sorted((b for b in bosses.values() if b["category"] == "weekly"), key=lambda b: b["mesos"])
    chosen = {}
    for boss in weekly:
        chosen.setdefault(tracker.group(boss), {"difficulty": boss["difficulty"], "party": 1})
    tracker.configure(A, bosses=chosen)
    names = [f"{c['difficulty']} {key.partition(':')[2]}" for key, c in chosen.items()]
    assert len(names) > tracker.WEEKLY_LIMIT
    for name in names:
        tracker.set_clear(A, name, 1, profile(), NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    values = sorted((b["value"] for b in row["bosses"] if b["category"] == "weekly"), reverse=True)
    assert row["earned"] == sum(values[: tracker.WEEKLY_LIMIT]) == row["possible"]
    assert row["done"]


def test_daily_bosses_count_up_to_seven_clears():
    # Zakum is both a daily (Normal) and a weekly (Chaos) boss; a character can do both.
    tracker.configure(A, bosses={"daily:Zakum": {"difficulty": "Normal", "party": 1}, "weekly:Zakum": {"difficulty": "Chaos", "party": 1}})
    tracker.set_clear(A, "Normal Zakum", 3, profile(), NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    zakum = next(b for b in row["bosses"] if b["name"] == "Normal Zakum")
    chaos = next(b for b in row["bosses"] if b["name"] == "Chaos Zakum")
    assert (zakum["count"], zakum["limit"]) == (3, 7)
    assert row["earned"] == zakum["value"] * 3 and row["possible"] == zakum["value"] * 7 + chaos["value"]
    with pytest.raises(ValueError, match="0 to 7"):
        tracker.set_clear(A, "Normal Zakum", 8, profile(), NOW)


def test_black_mage_clears_once_a_month():
    tracker.configure(A, bosses={"monthly:Black Mage": {"difficulty": "Hard", "party": 6}})
    earlier = datetime(2026, 9, 10, tzinfo=UTC)
    tracker.set_clear(A, "Hard Black Mage", 1, profile(), earlier)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["bosses"][0]["cleared_this_month"] and row["possible"] == 0 and row["done"]
    with pytest.raises(ValueError, match="already cleared this month"):
        tracker.set_clear(A, "Hard Black Mage", 1, profile(), NOW)
    # October starts a new month.
    tracker.set_clear(A, "Hard Black Mage", 1, profile(), datetime(2026, 10, 2, tzinfo=UTC))


def test_clears_require_an_enabled_boss_and_keep_past_weeks():
    with pytest.raises(ValueError, match="Add this boss"):
        tracker.set_clear(A, "Hard Lotus", 1, profile(), NOW)
    tracker.configure(A, bosses={"weekly:Lotus": {"difficulty": "Hard", "party": 1}})
    tracker.set_clear(A, "Hard Lotus", 1, profile(), datetime(2026, 9, 20, tzinfo=UTC))
    data = tracker.summary([profile()], NOW)
    assert data["characters"][0]["earned"] == 0
    assert data["history"][1] == {"week": "2026-09-17", "mesos": data["characters"][0]["bosses"][0]["value"]}


def test_world_limit_counts_every_crystal_in_that_world():
    tracker.configure(A, bosses={"daily:Zakum": {"difficulty": "Normal", "party": 1}})
    tracker.configure(B, bosses={"daily:Zakum": {"difficulty": "Normal", "party": 1}})
    tracker.set_clear(A, "Normal Zakum", 7, profile(A), NOW)
    tracker.set_clear(B, "Normal Zakum", 2, profile(B, world_id=1), NOW)
    worlds = {w["world"]: w["crystals"] for w in tracker.summary([profile(A), profile(B, world_id=1)], NOW)["worlds"]}
    assert worlds == {"Kronos": 7, "Bera": 2}


def test_drops_validate_and_are_removed_with_their_character():
    entry = tracker.add_drop({"character": A, "item": "Dreamy Belt", "date": "2026-09-28", "note": " First belt "}, {A})
    assert (entry["boss"], entry["note"]) == ("Lucid", "First belt")
    with pytest.raises(ValueError, match="roster"):
        tracker.add_drop({"character": B, "item": "Dreamy Belt", "date": "2026-09-28"}, {A})
    with pytest.raises(ValueError, match="item"):
        tracker.add_drop({"character": A, "item": "Mystery", "date": "2026-09-28"}, {A})
    with pytest.raises(ValueError, match="date"):
        tracker.add_drop({"character": A, "item": "Dreamy Belt", "date": "yesterday"}, {A})
    badge = tracker.add_drop({"character": A, "item": "Genesis Badge", "date": "2026-09-28"}, {A})
    tracker.update_drop(entry["id"], {"character": A, "item": "Cursed Red Spellbook", "date": "2026-09-29"}, {A})
    assert tracker.read()["drops"][0] | {"id": None} == {"id": None, "character": A, "item": "Cursed Red Spellbook", "boss": "Will", "date": "2026-09-29", "note": ""}
    tracker.delete_drop(badge["id"])
    tracker.configure(A, world="Kronos")
    tracker.forget(A)
    assert tracker.read() == {"characters": {}, "drops": []}


def test_bossing_routes_look_up_worlds_once_and_forget_deleted_characters(client, monkeypatch):
    lookups = []

    def ranking(name):
        lookups.append(name)
        return {"worldID": 70}

    monkeypatch.setattr(characters, "_ranking", ranking)
    def put(path, body):
        return client.put(path, json=body, base_url=BASE, headers={"X-Hascone-Token": app.TOKEN})

    data = get(client, "/api/bossing").json
    assert data["characters"][0]["world"] == "Hyperion" and lookups == ["Example"]
    get(client, "/api/bossing")
    assert lookups == ["Example"]
    assert put(f"/api/bossing/characters/{ID}", {"bosses": {"weekly:Lotus": {"difficulty": "Hard", "party": 1}}}).status_code == 200
    data = put(f"/api/bossing/characters/{ID}/clears", {"boss": "Hard Lotus", "count": 1}).json
    assert data["characters"][0]["earned"] == data["characters"][0]["bosses"][0]["value"]
    assert put(f"/api/bossing/characters/{ID}/clears", {"boss": "Hard Lotus", "count": 2}).status_code == 400
    assert client.delete(f"/api/characters/{ID}", base_url=BASE, headers={"X-Hascone-Token": app.TOKEN}).status_code == 200
    assert ID not in tracker.read()["characters"]


def test_early_saves_keyed_by_boss_alone_still_load():
    tracker.PATH.write_text('{"characters": {"' + A + '": {"world": null, "bosses": {"Damien": {"difficulty": "Hard", "party": 1}}, "clears": {}}}, "drops": []}')
    assert tracker.read()["characters"][A]["bosses"] == {"weekly:Damien": {"difficulty": "Hard", "party": 1}}
    assert [b["name"] for b in tracker.summary([profile()], NOW)["characters"][0]["bosses"]] == ["Hard Damien"]


def test_choices_follow_bosses_that_changed_category():
    # v.272 made these weekly bosses daily; the moved choice replaces an easier daily one.
    old = {"daily:Hilla": {"difficulty": "Normal", "party": 1}, "weekly:Hilla": {"difficulty": "Hard", "party": 1},
           "weekly:Cygnus": {"difficulty": "Normal", "party": 2}, "weekly:Zakum": {"difficulty": "Chaos", "party": 1}}
    expected = {"daily:Hilla": old["weekly:Hilla"], "daily:Cygnus": old["weekly:Cygnus"], "weekly:Zakum": old["weekly:Zakum"]}
    for choices in (old, dict(reversed(old.items()))):
        tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": choices, "clears": {}}}, "drops": []}))
        assert tracker.read()["characters"][A]["bosses"] == expected


def test_past_income_from_a_removed_boss_is_kept():
    clears = {"2026-09-17T00:00:00+00:00": {"Easy Cygnus": {"count": 1, "mesos": 45_562_500, "on": "2026-09-20T00:00:00+00:00"}}}
    tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": {"weekly:Cygnus": {"difficulty": "Easy", "party": 1}}, "clears": clears}}, "drops": []}))
    data = tracker.summary([profile()], NOW)
    assert data["history"][1]["mesos"] == 45_562_500 and data["characters"][0]["bosses"] == []


def test_past_clears_keep_the_weekly_limit_after_a_boss_becomes_daily():
    top, seen = [], set()
    for boss in sorted(tracker.catalog()[1].values(), key=lambda b: -b["mesos"]):
        if boss["category"] == "weekly" and boss["base"] not in seen:
            seen.add(boss["base"])
            top.append(boss)
    on = "2026-09-20T00:00:00+00:00"
    clears = {b["name"]: {"count": 1, "mesos": b["mesos"], "on": on} for b in top[:tracker.WEEKLY_LIMIT]}
    expected = sum(c["mesos"] for c in clears.values())
    clears |= {name: {"count": 1, "mesos": 11_250_000, "on": on} for name in tracker.FORMERLY_WEEKLY}
    tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": {}, "clears": {"2026-09-17T00:00:00+00:00": clears}}}, "drops": []}))
    assert tracker.summary([profile()], NOW)["history"][1]["mesos"] == expected


def test_new_clears_remember_their_category():
    tracker.configure(A, bosses={"daily:Cygnus": {"difficulty": "Normal", "party": 1}})
    tracker.set_clear(A, "Normal Cygnus", 3, profile(), NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["earned"] == row["bosses"][0]["value"] * 3 and row["unlisted"] == []


def test_clears_of_replaced_or_removed_bosses_stay_visible_and_removable():
    on, week = "2026-09-28T00:00:00+00:00", "2026-09-24T00:00:00+00:00"
    clears = {"Normal Hilla": {"count": 7, "mesos": 4_000_000, "on": on}, "Hard Hilla": {"count": 1, "mesos": 56_250_000, "on": on},
              "Easy Cygnus": {"count": 1, "mesos": 45_562_500, "on": on}}
    bosses = {"daily:Hilla": {"difficulty": "Normal", "party": 1}, "weekly:Hilla": {"difficulty": "Hard", "party": 1}}
    tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": bosses, "clears": {week: clears}}}, "drops": []}))
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["unlisted"] == [{"name": "Easy Cygnus", "count": 1, "mesos": 45_562_500}, {"name": "Normal Hilla", "count": 7, "mesos": 28_000_000}]
    assert row["earned"] == 129_812_500 <= row["possible"]
    with pytest.raises(ValueError, match="Add this boss"):
        tracker.set_clear(A, "Normal Hilla", 6, profile(), NOW)
    tracker.set_clear(A, "Normal Hilla", 0, profile(), NOW)
    tracker.set_clear(A, "Easy Cygnus", 0, profile(), NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["unlisted"] == [] and row["earned"] == 56_250_000


def test_possible_income_counts_a_boss_once_after_its_difficulty_changes():
    def row():
        return tracker.summary([profile()], NOW)["characters"][0]

    def pick(key, difficulty):
        tracker.configure(A, bosses={key: {"difficulty": difficulty, "party": 1}})

    pick("weekly:Limbo", "Normal")
    tracker.set_clear(A, "Normal Limbo", 1, profile(), NOW)
    cleared = row()["earned"]
    pick("weekly:Limbo", "Hard")
    assert (row()["earned"], row()["possible"]) == (cleared, cleared)  # This week's Limbo clear is used up.
    tracker.set_clear(A, "Normal Limbo", 0, profile(), NOW)
    assert row()["possible"] == row()["bosses"][0]["value"] > cleared

    pick("daily:Hilla", "Normal")
    tracker.set_clear(A, "Normal Hilla", 3, profile(), NOW)
    cleared = row()["earned"]
    pick("daily:Hilla", "Hard")
    assert row()["possible"] == cleared + 4 * row()["bosses"][0]["value"]
    tracker.set_clear(A, "Hard Hilla", 4, profile(), NOW)
    assert row()["possible"] == row()["earned"] and row()["done"]


def test_a_kept_clear_uses_up_the_new_difficulty():
    tracker.configure(A, bosses={"weekly:Limbo": {"difficulty": "Normal", "party": 1}}, now=NOW)
    tracker.set_clear(A, "Normal Limbo", 1, profile(), NOW)
    tracker.configure(A, bosses={"weekly:Limbo": {"difficulty": "Hard", "party": 1}}, now=NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert (row["bosses"][0]["limit"], row["bosses"][0]["shared"]) == (0, [{"name": "Normal Limbo", "count": 1}])
    assert row["done"] and row["weekly_cleared"] == 1
    with pytest.raises(ValueError, match="Normal Limbo count toward Hard Limbo"):
        tracker.set_clear(A, "Hard Limbo", 1, profile(), NOW)
    tracker.set_clear(A, "Hard Limbo", 1, profile(), NOW + timedelta(weeks=1))


def test_clears_marked_twice_before_the_limit_was_shared_can_still_be_taken_back():
    on, week = "2026-09-28T00:00:00+00:00", "2026-09-24T00:00:00+00:00"
    clears = {n: {"category": "weekly", "count": 1, "mesos": 5, "on": on} for n in ("Normal Limbo", "Hard Limbo")}
    tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": {"weekly:Limbo": {"difficulty": "Hard", "party": 1}}, "clears": {week: clears}}}, "drops": []}))
    assert tracker.summary([profile()], NOW)["characters"][0]["bosses"][0]["limit"] == 1
    tracker.set_clear(A, "Hard Limbo", 1, profile(), NOW)
    tracker.set_clear(A, "Hard Limbo", 0, profile(), NOW)
    assert list(tracker.read()["characters"][A]["clears"][week]) == ["Normal Limbo"]


def test_clears_can_be_removed_with_the_change_and_past_weeks_stay():
    before = NOW - timedelta(weeks=1)
    tracker.configure(A, bosses={"weekly:Limbo": {"difficulty": "Normal", "party": 1}}, now=NOW)
    for when in (before, NOW):
        tracker.set_clear(A, "Normal Limbo", 1, profile(), when)
    tracker.configure(A, bosses={"weekly:Limbo": {"difficulty": "Hard", "party": 2}}, remove_clears=["Normal Limbo", "Not cleared"], now=NOW)
    data = tracker.summary([profile()], NOW)
    row = data["characters"][0]
    assert row["earned"] == 0 and row["unlisted"] == [] and row["bosses"][0]["limit"] == 1
    assert data["history"][1]["mesos"] > 0
    for bad in ("Normal Limbo", [1], None):
        with pytest.raises(ValueError, match="Invalid clears"):
            tracker.configure(A, remove_clears=bad, now=NOW)


def test_kept_daily_clears_keep_their_income_when_more_are_added():
    def pick(difficulty, party):
        tracker.configure(A, bosses={"daily:Hilla": {"difficulty": difficulty, "party": party}}, now=NOW)

    def step(count):
        tracker.set_clear(A, "Normal Hilla", count, profile(), NOW)
        return tracker.summary([profile()], NOW)["characters"][0]

    pick("Normal", 1)
    solo = step(5)["earned"] // 5
    pick("Normal", 2)
    assert step(6)["earned"] == 5 * solo + solo // 2
    row = step(7)
    assert row["earned"] == row["possible"] == 5 * solo + 2 * (solo // 2)
    assert step(5)["earned"] == 5 * solo  # The latest clears are taken back first.
    assert step(4)["earned"] == 4 * solo
    step(6)
    pick("Hard", 1)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["unlisted"] == [{"name": "Normal Hilla", "count": 6, "mesos": 4 * solo + 2 * (solo // 2)}]


def test_a_clear_saved_as_weekly_is_repriced_when_daily_ones_are_added():
    clears = {"2026-09-24T00:00:00+00:00": {"Hard Hilla": {"count": 1, "mesos": 56_250_000, "on": "2026-09-28T00:00:00+00:00"}}}
    tracker.PATH.write_text(json.dumps({"characters": {A: {"world": None, "bosses": {"weekly:Hilla": {"difficulty": "Hard", "party": 1}}, "clears": clears}}, "drops": []}))
    tracker.set_clear(A, "Hard Hilla", 2, profile(), NOW)
    row = tracker.summary([profile()], NOW)["characters"][0]
    assert row["earned"] == 2 * row["bosses"][0]["value"]


def test_a_daily_and_a_weekly_zakum_do_not_share_clears():
    tracker.configure(A, bosses={"weekly:Zakum": {"difficulty": "Chaos", "party": 1}, "daily:Zakum": {"difficulty": "Easy", "party": 1}})
    tracker.set_clear(A, "Easy Zakum", 2, profile(), NOW)
    before = tracker.summary([profile()], NOW)["characters"][0]
    values = {b["name"]: b["value"] for b in before["bosses"]}
    tracker.configure(A, bosses={"weekly:Zakum": {"difficulty": "Chaos", "party": 1}})
    after = tracker.summary([profile()], NOW)["characters"][0]
    assert after["possible"] == values["Chaos Zakum"] + 2 * values["Easy Zakum"]


def test_bellona_is_a_weekly_boss_for_up_to_three():
    _, bosses = tracker.catalog()
    assert [(bosses[f"{d} Bellona"]["category"], bosses[f"{d} Bellona"]["party_max"]) for d in ("Easy", "Normal", "Hard")] == [("weekly", 3)] * 3


def test_bellona_is_listed_between_malefic_star_and_limbo():
    order = list(dict.fromkeys(b["base"] for b in tracker.catalog()[0]["bosses"]))
    at = order.index("Bellona")
    assert order[at - 1:at + 2] == ["Malefic Star", "Bellona", "Limbo"]


def test_every_boss_has_a_portrait():
    for boss in tracker.catalog()[0]["bosses"]:
        assert (Path(app.__file__).parent / "web" / "bosses" / f"{boss['icon']}.png").is_file(), boss["name"]


def test_every_drop_has_an_icon_and_a_known_boss():
    bases = {boss["base"] for boss in tracker.catalog()[0]["bosses"]}
    for item in tracker.drop_items()[0]:
        assert (Path(app.__file__).parent / "web" / "items" / f"{item['id']}.png").is_file(), item["name"]
        assert not item["boss"] or item["boss"] in bases, item["name"]


@pytest.mark.parametrize("job,expected", [("Hero", ["warrior"]), ("Kanna", ["magician"]), ("Mercedes", ["bowman"]), ("Shadower", ["thief"]), ("Corsair", ["pirate"]), ("MoXuan", ["pirate"]), ("Xenon", ["thief", "pirate"]), ("ErelLight", ["warrior"]), ("Lethe", ["magician"]), ("DemonAvenger", ["warrior"])])
def test_class_branches_for_class_locked_drops(job, expected):
    assert tracker.branches(job) == expected


def test_every_class_has_a_branch():
    from utils.payload_data import read_payload_json

    for row in read_payload_json("src/flaming_data/classes.json"):
        assert tracker.branches(row["class"]), row["class"]
