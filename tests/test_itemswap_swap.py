import copy
import json
from pathlib import Path

import pytest

from itemswap import prefill, swap
from itemswap import service as swap_service
from scouter import client, profiles, service

HERO = profiles.class_info("Hero")
CASE = json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))["cases"][0]


def ring_swap(enabled=True):
    return {"enabled": enabled, "current": {"item": "giant-fear"}, "candidate": {"item": "whisper-of-the-source"}}


def config(**slots):
    return {"slots": slots, "groups": []}


def test_delta_is_candidate_minus_current_over_enabled_slots_only():
    result = swap.compute(HERO, config(ring_1=ring_swap(), ring_2={**ring_swap(False)}))
    assert result["delta"] == {"mainStat": 5, "subStat": 5, "atk": 1}
    assert result["changes"] == {"mainStat": "5", "subStat": "5", "atk": "1"}
    assert result["slots"]["ring_2"]["delta"] == {"mainStat": 5, "subStat": 5, "atk": 1}
    assert result["blockers"] == []


def test_disabled_slot_keeps_its_inputs_and_toggling_restores_the_delta():
    cfg = config(ring_1=ring_swap())
    on = swap.compute(HERO, cfg)["delta"]
    cfg["slots"]["ring_1"]["enabled"] = False
    off = swap.compute(HERO, cfg)
    assert off["delta"] == {} and cfg["slots"]["ring_1"]["candidate"] == {"item": "whisper-of-the-source"}
    assert "Turn on at least one" in off["blockers"][0]
    cfg["slots"]["ring_1"]["enabled"] = True
    assert swap.compute(HERO, cfg)["delta"] == on


def test_same_item_and_inputs_on_both_sides_contribute_nothing():
    side = {"item": "warrior:eternal-warrior-hat", "stars": 22, "potential": {"mainStatPer": 30}}
    result = swap.compute(HERO, config(hat={"enabled": True, "current": side, "candidate": copy.deepcopy(side)}))
    assert result["delta"] == {} and result["changes"] == {}


def test_custom_groups_take_signed_values_and_skip_disabled_groups():
    groups = [
        {"id": "a", "name": "Pitched 3 -> 2", "enabled": True, "fields": {"bossDmg": "-10", "atk": 5}},
        {"id": "b", "name": "Brilliant 0 -> 2", "enabled": True, "fields": {"bossDmg": 10, "finalDmg": "-2.5"}},
        {"id": "c", "name": "Ignored", "enabled": False, "fields": {"mainStat": 100}},
    ]
    result = swap.compute(HERO, {"slots": {}, "groups": groups})
    # Losing x1.025 final damage is 1 / 1.025 - 1.
    assert result["delta"] == {"atk": 5, "finalDmg": -2.439024}
    assert result["group_total"] == result["delta"]
    assert [g["delta"] for g in result["groups"]] == [{"atk": 5, "bossDmg": -10}, {"bossDmg": 10, "finalDmg": -2.439024},
                                                      {"mainStat": 100}]


def test_swaps_saved_with_a_lose_mode_still_subtract():
    groups = [
        {"id": "a", "name": "Lose Pitched 3-set", "enabled": True, "mode": "lose", "fields": {"bossDmg": "10", "atk": 5}},
        {"id": "b", "name": "Gain Brilliant 2-set", "enabled": True, "mode": "gain", "fields": {"bossDmg": 10}},
        {"id": "c", "name": "Ignored", "enabled": False, "mode": "gain", "fields": {"mainStat": 100}},
    ]
    result = swap.compute(HERO, {"slots": {}, "groups": groups})
    assert result["delta"] == {"atk": -5}
    assert [g["delta"] for g in result["groups"]] == [{"atk": -5, "bossDmg": -10}, {"bossDmg": 10}, {"mainStat": 100}]
    groups[0]["fields"] = {"bossDmg": 10}
    assert swap.compute(HERO, {"slots": {}, "groups": groups})["delta"] == {}


def test_fractional_whole_number_fields_are_reported_not_rounded():
    groups = [{"id": "a", "name": "x", "enabled": True, "mode": "gain", "fields": {"mainStat": "1.5"}}]
    result = swap.compute(HERO, {"slots": {}, "groups": groups})
    assert any("whole number" in b for b in result["blockers"])
    assert result["changes"] == {}


def test_unlisted_current_item_blocks_until_base_stats_or_acknowledged():
    current = {"item": "custom", "unlisted": True, "scanned_name": "Odd Ring", "custom_base": {}}
    entry = {"enabled": True, "current": current, "candidate": {"item": "whisper-of-the-source"}}
    assert any("not in the item list" in b for b in swap.compute(HERO, config(ring_1=entry))["blockers"])
    entry["current"]["no_base"] = True
    assert swap.compute(HERO, config(ring_1=entry))["blockers"] == []
    entry["current"].update(no_base=False, custom_base={"str": 5})
    assert swap.compute(HERO, config(ring_1=entry))["blockers"] == []


def test_demon_avenger_is_blocked_with_a_reason():
    result = swap.compute(profiles.class_info("Demon Avenger"), config(ring_1=ring_swap()))
    assert result["changes"] == {} and "Demon Avenger" in result["blockers"][0]


def test_enabled_slot_needs_a_candidate_and_invalid_input_blocks():
    result = swap.compute(HERO, config(ring_1={"enabled": True, "current": {"item": "giant-fear"}, "candidate": {}}))
    assert any("Choose a candidate" in b for b in result["blockers"])
    bad = {"enabled": True, "current": {"item": "giant-fear"}, "candidate": {"item": "giant-fear", "stars": 99}}
    result = swap.compute(HERO, config(ring_1=bad))
    assert "at most 30" in result["errors"]["ring_1"] and result["blockers"]
    bad["enabled"] = False
    assert "at most 30" in swap.compute(HERO, config(ring_1=bad))["errors"]["ring_1"]


@pytest.mark.parametrize(
    "cfg",
    [None, {"slots": []}, {"slots": {"weapon": {}}}, {"slots": {"android": {}}}, {"groups": [{"mode": "maybe"}]},
     {"groups": [{"mode": "gain", "name": "x" * 81}]}, {"slots": {"hat": {"current": "Eternal"}}}],
)
def test_malformed_config_rejected(cfg):
    with pytest.raises(ValueError):
        swap.compute(HERO, cfg)


def test_duplicate_rings_warn_and_set_pieces_are_hinted():
    cfg = config(
        ring_1={"enabled": True, "current": {"item": "giant-fear"}, "candidate": {"item": "whisper-of-the-source"}},
        ring_2={"enabled": False, "current": {"item": "whisper-of-the-source"}, "candidate": {}},
    )
    result = swap.compute(HERO, cfg)
    assert "Whisper of the Source is in both ring_1 and ring_2" in result["warnings"][0]
    # Both sets are counted automatically now, so nothing is left for the hint. The same ring twice is one piece.
    assert result["set_hint"] == []
    assert result["sets"] == [{"set": "Pitched Boss", "id": "pitched_boss", "before": 1, "after": 0, "delta": {}}]


def test_prefill_reads_scanned_potential_flames_and_stars():
    item = {
        "name": "Eternal Knight Helm",
        "starforce": {"status": "scanned", "stars": 19, "max_stars": 30},
        "stats": [{"name": "STR", "value": 114, "percent": False}, {"name": "All Stats", "value": 5, "percent": True},
                  {"name": "Attack Power", "value": 5, "percent": False}, {"name": "Jump", "value": 5}],
        "potential": {"lines": ["Skill Cooldowns -2 sec", "DEX:+10%", "Damage +9%", "Boss Damage +30%",
                                "Enables the <Decent Combat Orders> skill", "Mystery line"]},
    }
    side, notes = prefill.side("hat", item, HERO)
    assert side["item"] == "warrior:eternal-warrior-hat" and side["stars"] == 19
    assert side["flame"] == {"str": 114, "allStatPer": 5, "att": 5}
    assert side["potential"] == {"coolTimeReduce": 2, "subStatPer": 10, "damage": 9, "bossDmg": 30}
    assert notes == ["Not counted: Mystery line"]


def test_prefill_combines_ied_lines():
    lines = ["Ignore Enemy Defense: +40%", "Ignore Enemy Defense: +40%", "Ignore Enemy Defense: +30%"]
    side, _ = prefill.side("hat", {"name": "Eternal Knight Helm", "potential": {"lines": lines}}, HERO)
    assert side["potential"] == {"ignoreGuard": 74.8}


def test_prefill_flags_unlisted_items_and_astra_stage():
    side, notes = prefill.side("ring_4", {"name": "Lv. 1 Event Ring", "required_level": 110}, HERO)
    assert side == {"item": "custom", "scanned_name": "Lv. 1 Event Ring", "stars": 0, "unlisted": True,
                    "custom_base": {}, "custom_level": 110, "flame": {}, "potential": {}}
    assert "not in the item list" in notes[0]
    astra = {"name": "Astra Force Shield", "starforce": {"status": "scanned", "stars": 18, "max_stars": 20}}
    side, notes = prefill.side("secondary", astra, profiles.class_info("Demon Slayer"))
    assert side["variant"] == {"stage": 2, "version": 1} and side["pick_variant"]
    assert "stage 2" in notes[0]
    assert prefill.side("hat", None, HERO) == ({"item": None, "scanned_name": None}, [])


def test_zero_cannot_swap_the_secondary_but_other_classes_can(monkeypatch):
    info = profiles.class_info("Zero")
    assert set(swap.swappable_slots(HERO)) - set(swap.swappable_slots(info)) == {"secondary"}
    entry = {"enabled": True, "current": {"item": None}, "candidate": {"item": "warrior:astra-hourglass"}}
    with pytest.raises(ValueError, match="secondary cannot be swapped"):
        swap.compute(info, config(secondary=entry))
    assert swap.compute(info, config(ring_1=ring_swap()))["blockers"] == []
    gear = {"equipment": {"weapon": {"name": "Lazuli Type 9"}, "secondary": {"name": "Lapis Type 9"}}}
    monkeypatch.setattr(swap_service, "_gear", lambda _: gear)
    for job, disabled in (("Zero", True), ("Hero", False)):
        monkeypatch.setattr(profiles, "load", lambda _, job=job: {"class_info": profiles.class_info(job), "inputs": {}})
        data = swap_service.catalog_payload("x")
        assert ("secondary" in data["unswappable"]) is disabled
        assert ("secondary" not in data["slots"]) is disabled and ("secondary" not in data["current"]) is disabled


def test_scanned_fairy_heart_is_a_listed_item():
    heart = {"name": "Fairy Heart", "starforce": {"status": "scanned", "stars": 8}}
    side, notes = prefill.side("heart", heart, HERO)
    assert side["item"] == "fairy-heart" and side["stars"] == 8 and "unlisted" not in side and not notes


def test_preview_uses_the_saved_class(monkeypatch):
    monkeypatch.setattr(profiles, "load", lambda _: {"class_info": HERO, "inputs": {}})
    assert swap_service.preview("x", config(ring_1=ring_swap()))["changes"] == {"mainStat": "5", "subStat": "5",
                                                                                  "atk": "1"}


def test_preview_uses_the_chosen_calculations_inputs(monkeypatch):
    saved = {"special": {"isReboot": True, "restraintRing": "6", "continuosRing": "0", "weaponRing": "0",
                         "ringOfSum": "0", "riskTaker": "0"}}
    data = {"class_info": HERO, "inputs": {}, "history": [{"id": "new", "input": saved}, {"id": "legacy"}]}
    monkeypatch.setattr(profiles, "load", lambda _: copy.deepcopy(data))
    cfg = config(ring_1={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "finite-red-beryl-ring"}})
    result = swap_service.preview("x", {"result_id": "new", "config": cfg})
    assert result["rings"] == [{"type": "restraint", "ring": "Ring of Restraint", "before": 6, "after": 4}]
    assert swap_service.NO_INPUTS not in result["blockers"]
    # The editor's rental note and set summary follow the same calculation: its world type and weapon.
    assert result["interactive"] is False and result["weapon_saved"] is False
    # A calculation saved without its inputs still previews from the current inputs, and says why Simulate will
    # refuse it instead of failing only once Simulate is pressed.
    legacy = swap_service.preview("x", {"result_id": "legacy", "config": cfg})
    assert "rings" in legacy and swap_service.NO_INPUTS in legacy["blockers"]
    with pytest.raises(ValueError, match="existing saved calculation"):
        swap_service.preview("x", {"result_id": "gone", "config": cfg})


def test_the_same_totem_in_two_slots_warns():
    cfg = config(totem_1={"enabled": False, "current": {"item": "arthur-totem"}},
                 totem_2={"enabled": True, "current": {"item": None}, "candidate": {"item": "arthur-totem"}})
    warnings = swap.compute(HERO, cfg)["warnings"]
    assert any("Arthur Totem is in both totem_1 and totem_2" in w for w in warnings)


def baseline():
    return {"id": "original", "input": copy.deepcopy(CASE["user"]),
            "damage": {"calculatedData": copy.deepcopy(CASE["calculated"])}, "simulations": [{"id": "old"}]}


def test_swap_simulation_makes_one_call_and_saves_the_full_config(monkeypatch, inline):
    data = {"class_info": HERO, "history": [baseline()]}
    monkeypatch.setattr(profiles, "load", lambda _: copy.deepcopy(data))
    writes, calls = [], []
    monkeypatch.setattr(profiles, "write", lambda identifier, value: writes.append(value))
    monkeypatch.setattr(client, "simulate", lambda payload, event: calls.append(payload) or CASE["calculated"])
    cfg = config(ring_1=ring_swap(), ring_2=ring_swap(False),
                 hat={"enabled": True, "current": {"item": "warrior:faf-warrior-hat"},
                      "candidate": {"item": "warrior:eternal-warrior-hat"}})
    cfg["groups"] = [{"id": "g", "name": "Set", "enabled": True, "mode": "lose", "fields": {"bossDmg": 10}}]
    service.start_swap_simulation("x", {"result_id": "original", "config": cfg})
    assert len(calls) == 1
    assert calls[0]["simulator"]["bossDmg"] == "-10" and calls[0]["simulator"]["mainStat"] == "45"
    saved = writes[0]["history"][0]
    assert saved["simulations"] == [{"id": "old"}]
    run = saved["swap_runs"][0]
    assert run["config"] == cfg and run["config"]["slots"]["ring_2"]["candidate"] == {"item": "whisper-of-the-source"}
    assert run["enabled_slots"] == ["hat", "ring_1"]
    assert run["changes"] == {"atk": "9", "bossDmg": "-10", "ignoreGuard": "5.555556", "mainStat": "45",
                              "subStat": "45"}
    assert set(run["breakdown"]["slots"]) == {"hat", "ring_1"} and run["breakdown"]["groups"][0]["id"] == "g"
    assert run["baseline_id"] == "original" and "380" in run["scores"]
    assert service.state()["status"] == "complete"


def test_blocked_swap_never_reaches_maplescouter(monkeypatch):
    monkeypatch.setattr(profiles, "load", lambda _: {"class_info": HERO, "history": [baseline()]})
    monkeypatch.setattr(client, "simulate", lambda *_: pytest.fail("called MapleScouter"))
    monkeypatch.setattr(service, "_job", {"active": False})
    with pytest.raises(ValueError, match="Turn on at least one"):
        service.start_swap_simulation("x", {"result_id": "original", "config": config(ring_1=ring_swap(False))})
    with pytest.raises(ValueError, match="set up the item swap"):
        service.start_swap_simulation("x", {"result_id": "original", "changes": {}})


def test_deleting_a_saved_swap_keeps_the_others_and_the_calculation(monkeypatch):
    record = {**baseline(), "swap_runs": [{"id": "a"}, {"id": "b"}]}
    data = {"class_info": HERO, "history": [record, {"id": "newer"}]}
    monkeypatch.setattr(profiles, "load", lambda _: copy.deepcopy(data))
    writes = []
    monkeypatch.setattr(profiles, "write", lambda identifier, value: writes.append(value))
    service.delete_swap_run("x", "original", "a")
    saved = writes[0]["history"]
    assert saved[0]["swap_runs"] == [{"id": "b"}]
    assert saved[0]["simulations"] == [{"id": "old"}] and saved[0]["input"] == record["input"]
    assert saved[1] == {"id": "newer"}
    for missing in (("original", "a-typo"), ("gone", "b")):
        with pytest.raises(ValueError, match="not found"):
            service.delete_swap_run("x", *missing)


def test_ruin_force_shield_final_damage_is_a_multiplier():
    ds = profiles.class_info("Demon Slayer")
    rfs = {"item": "warrior:ruin-force-shield"}
    astra = {"item": "warrior:astra-force-shield", "variant": {"stage": 3, "version": 1}}
    lost = swap.compute(ds, config(secondary={"enabled": True, "current": rfs, "candidate": astra}))
    assert lost["delta"]["finalDmg"] == -9.090909 and lost["changes"]["finalDmg"] == "-9.090909"
    infused = swap.compute(ds, config(secondary={"enabled": True, "current": rfs,
                                                 "candidate": {**astra, "addons": {"rfs_infused": 1}}}))
    assert "finalDmg" not in infused["delta"]
    groups = [{"id": "g", "name": "x", "enabled": True, "fields": {"finalDmg": 10}}]
    both = swap.compute(ds, {"slots": {"secondary": {"enabled": True, "current": astra,
                                                     "candidate": {**astra, "addons": {"rfs_infused": 1}}}},
                             "groups": groups})
    assert both["delta"] == {"finalDmg": 21}


def test_ied_sources_combine_and_a_swap_sends_the_replacement_ratio():
    eternal = {"item": "warrior:eternal-warrior-hat"}
    lines = {**eternal, "potential": {"ignoreGuard": 64}}
    # 15% base and 64% potential leave 0.85 * 0.36 of the defense.
    result = swap.compute(HERO, config(hat={"enabled": True, "current": eternal, "candidate": lines}))
    assert result["slots"]["hat"]["candidate"]["ignoreGuard"] == 69.4
    assert result["delta"]["ignoreGuard"] == 64 and result["changes"]["ignoreGuard"] == "64"
    faf = {"item": "warrior:faf-warrior-hat"}
    upgrade = swap.compute(HERO, config(hat={"enabled": True, "current": faf, "candidate": eternal}))
    assert upgrade["delta"]["ignoreGuard"] == 5.555556 and upgrade["blockers"] == []


def test_groups_lose_ied_sources_and_combine_with_slots():
    groups = [{"id": "g", "name": "Lose set", "enabled": True, "fields": {"ignoreGuard": -10}},
              {"id": "h", "name": "Gain set", "enabled": True, "fields": {"ignoreGuard": 10}}]
    result = swap.compute(HERO, {"slots": {}, "groups": groups})
    assert result["groups"][0]["delta"] == {"ignoreGuard": -11.111111}
    assert result["delta"] == {} and result["group_total"] == {}


def test_removing_more_ied_than_the_field_allows_blocks_with_a_reason():
    eternal = {"item": "warrior:eternal-warrior-hat"}
    # 0.85 * 0.6 * 0.6 left; removing it all needs 1 / 0.306 - 1 = +226.8% more defense.
    lines = {**eternal, "potential": {"ignoreGuard": 64}}
    result = swap.compute(HERO, config(hat={"enabled": True, "current": lines, "candidate": {"item": "custom"}}))
    assert result["changes"] == {}
    assert any("remove more IED" in b and "-226.80%" in b for b in result["blockers"])


def test_items_cannot_ignore_all_defense():
    side = {"item": "custom", "custom_base": {"ignoreGuard": 100}}
    result = swap.compute(HERO, config(ring_1={"enabled": True, "current": {"item": "giant-fear"}, "candidate": side}))
    assert "below 100%" in result["errors"]["ring_1"]


XENON = profiles.class_info("Xenon")


def rent(slot, item, current=None, **context):
    cfg = config(**{slot: {"enabled": True, "current": {"item": current}, "candidate": {"item": item}}})
    return swap.compute(context.pop("info", HERO), cfg, context)


def test_rental_accessory_has_fixed_flame_and_potential():
    parts = rent("face", "red-beryl-face")["slots"]["face"]["parts"]["candidate"]
    assert parts["base"] == {"mainStat": 120, "subStat": 120, "atk": 75}
    assert parts["flame"] == {"mainStat": 85, "subStat": 30, "allStatPer": 5, "atk": 5}
    assert parts["potential"] == {"mainStatPer": 24}


def test_rental_accessory_for_xenon_uses_its_own_flame_and_all_stat_potential():
    parts = rent("face", "red-beryl-face", info=XENON)["slots"]["face"]["parts"]["candidate"]
    assert parts["flame"] == {"mainStat": 30, "subStat": 30, "ssubStat": 55, "allStatPer": 5, "atk": 5}
    assert parts["potential"] == {"allStatPer": 15}


def test_rental_bonus_potential_only_on_interactive_worlds():
    heroic = rent("belt", "red-beryl-belt")["slots"]["belt"]["parts"]["candidate"]["potential"]
    interactive = rent("belt", "red-beryl-belt", interactive=True)["slots"]["belt"]["parts"]["candidate"]["potential"]
    assert heroic == {"mainStatPer": 24} and interactive == {"mainStatPer": 35}
    xenon = rent("belt", "red-beryl-belt", info=XENON, interactive=True)["slots"]["belt"]["parts"]["candidate"]
    assert xenon["potential"] == {"allStatPer": 23}


def test_totem_slots_are_swappable_and_an_empty_current_totem_is_a_full_gain():
    assert swap.swappable_slots()[-3:] == ["totem_1", "totem_2", "totem_3"]
    result = rent("totem_1", "arthur-totem")
    assert result["slots"]["totem_1"]["delta"] == {"mainStat": 30, "subStat": 30, "atk": 15}
    assert result["force"] == {"arcane": 20, "sacred": 10}

    # A listed current totem is picked; a custom one is typed in, Arcane and Sacred Power included.
    same = swap.compute(HERO, config(totem_1={"enabled": True, "current": {"item": "arthur-totem"},
                                              "candidate": {"item": "flash-totem"}}))
    assert same["slots"]["totem_1"]["delta"] == {} and same["force"] == {}
    typed = {"item": "custom", "custom_base": {"str": 30, "dex": 30, "int": 30, "luk": 30, "att": 15},
             "custom_force": {"arcane": 20, "sacred": "10"}}
    same = swap.compute(HERO, config(totem_1={"enabled": True, "current": typed, "candidate": {"item": "flash-totem"}}))
    assert same["slots"]["totem_1"]["delta"] == {} and same["force"] == {}
    weaker = {"item": "custom", "custom_base": {"str": 10, "dex": 10, "att": 5}, "custom_force": {"arcane": 10}}
    result = swap.compute(HERO, config(totem_1={"enabled": True, "current": weaker,
                                                "candidate": {"item": "red-beryl-totem"}}))
    assert result["slots"]["totem_1"]["delta"] == {"mainStat": 20, "subStat": 20, "atk": 10}
    assert result["force"] == {"arcane": 10, "sacred": 10}
    # A custom candidate totem keeps the Arcane Power it is typed with.
    other = {"item": "custom", "custom_base": {"str": 30}, "custom_force": {"arcane": 20}}
    result = swap.compute(HERO, config(totem_1={"enabled": True, "current": {"item": "arthur-totem"},
                                                "candidate": other}))
    assert result["force"] == {"sacred": -10}
    bad = swap.compute(HERO, config(totem_1={"enabled": True, "current": {"item": "custom",
                                                                           "custom_force": {"arcane": -5}},
                                             "candidate": {"item": "red-beryl-totem"}}))
    assert "whole numbers of 0 or more" in bad["blockers"][0]


def test_a_totem_over_empty_totem_slots_warns_that_it_counts_in_full():
    assert swap.TOTEM_WARNING in rent("totem_1", "arthur-totem")["warnings"]
    # A custom current totem with nothing typed is still no totem.
    blank = config(totem_1={"enabled": True, "current": {"item": "custom", "custom_base": {}, "custom_force": {}},
                            "candidate": {"item": "arthur-totem"}})
    assert swap.TOTEM_WARNING in swap.compute(HERO, blank)["warnings"]
    # Any totem set as worn, in any totem slot, means the player filled them in.
    worn = config(totem_1={"enabled": False, "current": {"item": "jade-kettle-totem"}},
                  totem_2={"enabled": True, "current": {"item": None}, "candidate": {"item": "arthur-totem"}})
    assert swap.TOTEM_WARNING not in swap.compute(HERO, worn)["warnings"]
    typed = config(totem_1={"enabled": True, "current": {"item": "custom", "custom_base": {"str": 5}},
                            "candidate": {"item": "arthur-totem"}})
    assert swap.TOTEM_WARNING not in swap.compute(HERO, typed)["warnings"]
    # No totem candidate, no warning.
    assert swap.TOTEM_WARNING not in rent("face", "red-beryl-face")["warnings"]


def test_totems_already_worn_count_toward_their_set():
    # Wearing Arthur and Flash already: renting the Red Beryl Totem completes the 3-set.
    cfg = config(totem_1={"enabled": False, "current": {"item": "arthur-totem"}},
                 totem_2={"enabled": False, "current": {"item": "flash-totem"}},
                 totem_3={"enabled": True, "current": {"item": None}, "candidate": {"item": "red-beryl-totem"}})
    rows = swap.compute(HERO, cfg)["sets"]
    assert rows == [{"set": "Red Beryl Totem", "id": "red_beryl_totem", "before": 2, "after": 3, "delta": {"atk": 15}}]
    # Swapping one of three for a Guild Castle Brooch loses the set and gains nothing yet.
    cfg = config(totem_1={"enabled": False, "current": {"item": "arthur-totem"}},
                 totem_2={"enabled": False, "current": {"item": "flash-totem"}},
                 totem_3={"enabled": True, "current": {"item": "red-beryl-totem"},
                          "candidate": {"item": "guild-castle-red-brooch"}})
    rows = swap.compute(HERO, cfg)["sets"]
    assert [(r["id"], r["before"], r["after"], r["delta"]) for r in rows] == [
        ("red_beryl_totem", 3, 2, {"atk": -15}), ("guild_castle_brooch", 0, 1, {})]


def test_new_totem_sets_follow_their_tiers():
    def worn(*ids):
        return config(**{f"totem_{i + 1}": {"enabled": True, "current": {"item": None}, "candidate": {"item": item}}
                         for i, item in enumerate(ids)})

    brooch = swap.compute(HERO, worn("guild-castle-blue-brooch", "guild-castle-red-brooch"))["sets"]
    assert [(r["id"], r["delta"]) for r in brooch] == [("guild_castle_brooch", {"atk": 5})]
    full = swap.compute(HERO, worn("guild-castle-blue-brooch", "guild-castle-red-brooch", "guild-castle-green-brooch"))
    assert full["sets"][0]["delta"] == {"atk": 15}
    figurines = swap.compute(HERO, worn("beodog-figurine", "billy-figurine", "mansa-figurine"))
    assert figurines["sets"][0]["delta"] == {"atk": 10}
    assert figurines["slots"]["totem_1"]["delta"] == {"mainStat": 20, "atk": 7}
    antique = swap.compute(HERO, worn("horseback-riding-doll-totem", "jade-kettle-totem", "bronze-incense-burner-totem"))
    assert antique["sets"][0]["delta"] == {"atk": 15}


def test_replacing_a_special_ring_turns_its_skill_off():
    cfg = config(ring_1={"enabled": True, "current": {"item": "custom", "scanned_name": "Ring of Restraint"},
                         "candidate": {"item": "giant-fear"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4", "continuous": "0"}})
    assert result["ring_settings"] == {"special.restraintRing": "0"}
    assert result["rings"] == [{"type": "restraint", "ring": "Ring of Restraint", "before": 4, "after": 0}]


def test_both_rental_rings_set_both_skills():
    cfg = config(ring_1={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "finite-red-beryl-ring"}},
                 ring_2={"enabled": True, "current": {"item": "guardian-angel-ring"},
                         "candidate": {"item": "infinite-red-beryl-ring"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "2"}})
    assert result["ring_settings"] == {"special.restraintRing": "4", "special.continuosRing": "4"}
    # A Continuous Ring is the passive ring, so it runs with an active one.
    assert not any("Only one active" in w for w in result["warnings"])
    # The Finite ring has the same +4 all stats and +4 ATT/MATT as the Ring of Restraint it replaces.
    assert result["slots"]["ring_1"]["delta"] == {}
    # Over a Guardian Angel Ring, the Infinite ring's own stats count.
    assert result["slots"]["ring_2"]["candidate"] == {"mainStat": 4, "subStat": 4, "atk": 4}


def test_two_active_rings_warn_and_a_seed_ring_candidate_needs_a_level():
    cfg = config(ring_1={"enabled": True, "current": {"item": "giant-fear"}, "candidate": {"item": "risk-taker-ring"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4"}})
    assert "pick the skill level" in result["blockers"][0]
    cfg["slots"]["ring_1"]["candidate"]["ring_level"] = 4
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4"}})
    assert result["ring_settings"] == {"special.riskTaker": "4"} and not result["blockers"]
    assert "Only one active special skill ring" in result["warnings"][0]


def test_a_seed_ring_candidate_defaults_to_the_players_own_level():
    # Re-rolling the potential on your own Ring of Restraint: no level to pick, and no skill change.
    cfg = config(ring_1={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "ring-of-restraint", "potential": {"atkPer": 9}}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4"}})
    assert not result["blockers"] and result["ring_settings"] == {} and result["rings"] == []
    # A picked level still wins.
    cfg["slots"]["ring_1"]["candidate"]["ring_level"] = 2
    assert swap.compute(HERO, cfg, {"rings": {"restraint": "4"}})["ring_settings"] == {"special.restraintRing": "2"}


def test_custom_groups_that_look_like_set_effects_warn_about_double_counting():
    groups = [{"id": "a", "name": "Pitched 3 to 2", "enabled": True, "fields": {"bossDmg": 5}},
              {"id": "b", "name": "Familiars", "enabled": True, "fields": {"bossDmg": 5}},
              {"id": "c", "name": "Old set bonus", "enabled": False, "fields": {"bossDmg": 5}}]
    warnings = swap.compute(HERO, {"slots": {}, "groups": groups})["warnings"]
    assert len(warnings) == 1 and "Pitched 3 to 2" in warnings[0]


def test_group_names_that_only_share_a_word_with_a_set_do_not_warn():
    names = ["Guild skills", "Dawn Warrior link", "Superior potential", "Reinforced familiar", "Eternally grateful"]
    groups = [{"id": str(i), "name": n, "enabled": True, "fields": {"bossDmg": 5}} for i, n in enumerate(names)]
    assert swap.compute(HERO, {"slots": {}, "groups": groups})["warnings"] == []
    # The full set name still warns.
    groups = [{"id": "a", "name": "Guild Castle Brooch 3 -> 2", "enabled": True, "fields": {"att": -10}},
              {"id": "b", "name": "Superior Gollux 4 -> 3", "enabled": True, "fields": {"att": -5}}]
    assert len(swap.compute(HERO, {"slots": {}, "groups": groups})["warnings"]) == 2


def test_rental_targets_fill_an_empty_slot_before_replacing_an_item():
    current = {"pendant_1": {"item": None}, "pendant_2": {"item": "custom", "scanned_name": "Mystery"},
               "ring_1": {"item": None}, "ring_3": {"item": "kanna-ring"}, "ring_4": {"item": "custom", "scanned_name": "X"}}
    targets = swap_service.rental_targets(current)
    assert targets["red-beryl-pendant"] == "pendant_1"
    assert targets["finite-red-beryl-ring"] == "ring_1" and targets["infinite-red-beryl-ring"] == "paired"
    assert swap_service.rental_targets(current, alone=True)["infinite-red-beryl-ring"] == "ring_1"


def test_rental_defaults_follow_the_edited_current_items():
    # The scan misread ring_3; the player set it to their Ring of Restraint in the editor.
    slots = {"ring_1": {"enabled": False, "current": {"item": "giant-fear"}, "candidate": {}},
             "ring_2": {"enabled": False, "current": {"item": "kanna-ring"}, "candidate": {}},
             "ring_3": {"enabled": False, "current": {"item": "ring-of-restraint"}, "candidate": {}},
             "ring_4": {"enabled": False, "current": {"item": "whisper-of-the-source"}, "candidate": {}}}
    pieces = {r["id"]: r for r in swap_service.rentals_for({"slots": slots, "groups": []})}
    assert pieces["finite-red-beryl-ring"]["target"] == "ring_3"
    assert pieces["infinite-red-beryl-ring"]["target"] == "paired"
    # Slots the config leaves out count as empty, and an invalid config is refused.
    assert swap_service.rentals_for({"slots": {}, "groups": []})
    with pytest.raises(ValueError):
        swap_service.rentals_for({"slots": {"weapon": {}}, "groups": []})


def test_a_typed_in_custom_item_is_not_an_empty_slot():
    current = {"pendant_1": {"item": "custom", "custom_base": {"str": 50}}, "pendant_2": {"item": None},
               "ring_1": {"item": "custom", "custom_base": {"str": 40}}, "ring_2": {"item": None}}
    targets = swap_service.rental_targets(current, alone=True)
    assert targets["red-beryl-pendant"] == "pendant_2" and targets["finite-red-beryl-ring"] == "ring_2"


def test_rental_targets_pick_the_slot_each_piece_most_likely_replaces():
    current = {"pendant_1": {"item": "hilla-pendant"}, "pendant_2": {"item": "custom", "scanned_name": "Mystery"},
               "ring_1": {"item": "giant-fear"}, "ring_2": {"item": "custom", "scanned_name": "Ring of Restraint"},
               "ring_3": {"item": "kanna-ring"}, "ring_4": {"item": "whisper-of-the-source"},
               "face": {"item": "lotus-mark"}, "totem_1": {"item": None}, "totem_2": {"item": None},
               "totem_3": {"item": None}}
    targets = swap_service.rental_targets(current)
    assert targets["red-beryl-pendant"] == "pendant_2"
    # Both rental rings share one slot: the Finite ring replaces your Ring of Restraint, the Infinite one is paired.
    assert targets["finite-red-beryl-ring"] == "ring_2"
    assert targets["infinite-red-beryl-ring"] == "paired"
    assert targets["red-beryl-face"] == "face"
    totems = sorted(targets[t] for t in ("arthur-totem", "flash-totem", "red-beryl-totem"))
    assert totems == ["totem_1", "totem_2", "totem_3"]
    names = [p["name"] for p in swap_service.rentals(current)]
    assert names[:5] == ["Red Beryl Face Accessory", "Red Beryl Eye Accessory", "Red Beryl Earrings",
                         "Red Beryl Pendant", "Red Beryl Belt"] and len(names) == 10


def test_rental_rings_follow_whichever_pair_ring_is_in_a_slot():
    # A Continuous Ring in the slot: the Infinite ring replaces it and the Finite ring is paired.
    current = {"ring_1": {"item": "giant-fear"}, "ring_4": {"item": "custom", "scanned_name": "Continuous Ring"}}
    targets = swap_service.rental_targets(current)
    assert targets["infinite-red-beryl-ring"] == "ring_4" and targets["finite-red-beryl-ring"] == "paired"
    # Neither worn: the Finite ring takes the ring that costs the least, the Infinite one is paired.
    targets = swap_service.rental_targets({"ring_1": {"item": "giant-fear"}, "ring_2": {"item": "kanna-ring"}})
    assert targets["finite-red-beryl-ring"] == "ring_2" and targets["infinite-red-beryl-ring"] == "paired"


def test_rental_rings_when_you_own_one_both_or_neither():
    only_cont = {"ring_1": {"item": "giant-fear"}, "ring_4": {"item": "custom", "scanned_name": "Continuous Ring"}}
    alone = swap_service.rental_targets(only_cont, alone=True)
    # With a ring worn, a rental ring rented alone goes where it would with the other one.
    assert alone["infinite-red-beryl-ring"] == "ring_4" and alone["finite-red-beryl-ring"] == "paired"
    # Both worn in separate slots: each rental replaces its own type.
    both = {"ring_1": {"item": "custom", "scanned_name": "Ring of Restraint"},
            "ring_3": {"item": "custom", "scanned_name": "Continuous Ring"}, "ring_4": {"item": "giant-fear"}}
    targets = swap_service.rental_targets(both)
    assert targets["finite-red-beryl-ring"] == "ring_1" and targets["infinite-red-beryl-ring"] == "ring_3"
    # Neither worn: rented alone, the Infinite ring cannot be paired, so it takes the free ring too.
    neither = {"ring_1": {"item": "giant-fear"}, "ring_2": {"item": "kanna-ring"}}
    alone = swap_service.rental_targets(neither, alone=True)
    assert alone["infinite-red-beryl-ring"] == alone["finite-red-beryl-ring"] == "ring_2"
    pieces = {p["id"]: p for p in swap_service.rentals(neither)}
    assert pieces["infinite-red-beryl-ring"]["target"] == "paired" and pieces["infinite-red-beryl-ring"]["alone"] == "ring_2"
    assert "alone" not in pieces["red-beryl-face"]


def test_owning_only_one_of_the_pair():
    # Only a Ring of Restraint (no Continuous Ring): renting the Finite ring changes only the Restraint skill.
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "finite-red-beryl-ring"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "0"}})
    assert result["ring_settings"] == {"special.restraintRing": "4"} and not result["warnings"]
    # Adding the Infinite ring as its pair gives a Continuous Ring skill the player never had.
    cfg["paired"] = {"item": "infinite-red-beryl-ring"}
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "0"}})
    assert result["ring_settings"] == {"special.restraintRing": "4", "special.continuosRing": "4"}
    # Only a Continuous Ring: swapping it out drops just that skill.
    cfg = config(ring_4={"enabled": True, "current": {"item": "custom", "scanned_name": "Continuous Ring"},
                         "candidate": {"item": "giant-fear"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "0", "continuous": "5"}})
    assert result["ring_settings"] == {"special.continuosRing": "0"} and not result["blockers"]


def test_paired_ring_replaces_the_players_own_and_takes_no_slot():
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "finite-red-beryl-ring"}})
    cfg["paired"] = {"item": "infinite-red-beryl-ring"}
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "5"}})
    # Renting replaces the player's own Lv. 5 Continuous Ring with the Lv. 4 rental, and no other ring is touched.
    assert result["ring_settings"] == {"special.restraintRing": "4", "special.continuosRing": "4"}
    assert set(result["slots"]) == {"ring_4"} and not result["blockers"]
    # Either ring can be the one in the slot.
    cfg = config(ring_4={"enabled": True, "current": {"item": "custom", "scanned_name": "Continuous Ring"},
                         "candidate": {"item": "infinite-red-beryl-ring"}})
    cfg["paired"] = {"item": "finite-red-beryl-ring"}
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4", "continuous": "4"}})
    assert result["ring_settings"] == {} and not result["blockers"]
    # A paired ring on its own is a swap worth simulating.
    paired_only = swap.compute(HERO, {"slots": {"ring_4": {"current": {"item": "ring-of-restraint"}}},
                                      "groups": [], "paired": {"item": "infinite-red-beryl-ring"}},
                               {"rings": {"restraint": "6", "continuous": "0"}})
    assert paired_only["ring_settings"] == {"special.continuosRing": "4"} and not paired_only["blockers"]


def test_slot_ring_swapped_for_the_other_type_becomes_the_paired_ring():
    # Restraint Lv. 4 in the slot with your own Continuous Lv. 3 paired: the Infinite ring takes the slot and your
    # Restraint rides along in place of your own Continuous Ring.
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "infinite-red-beryl-ring"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4", "continuous": "3"}})
    assert result["ring_settings"] == {"special.continuosRing": "4"} and not result["blockers"]
    # Your own Continuous Lv. 5 is displaced too, not kept as the higher level: you wear Restraint 4 + Continuous 4.
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4", "continuous": "5"}})
    assert result["ring_settings"] == {"special.continuosRing": "4"} and not result["blockers"]
    # The same with a Restraint picked by hand as the paired ring.
    picked = {**cfg, "paired": {"item": "finite-red-beryl-ring"}}
    result = swap.compute(HERO, picked, {"rings": {"restraint": "6", "continuous": "5"}})
    assert result["ring_settings"] == {"special.restraintRing": "4", "special.continuosRing": "4"}
    # A paired ring picked by hand still wins.
    cfg["paired"] = {"item": "finite-red-beryl-ring"}
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "3"}})
    assert result["ring_settings"] == {"special.restraintRing": "4", "special.continuosRing": "4"}
    # Swapped for a non-special ring, it is still lost along with your paired ring.
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "giant-fear"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "4", "continuous": "3"}})
    assert result["ring_settings"] == {"special.restraintRing": "0", "special.continuosRing": "0"}


def test_paired_ring_needs_the_other_ring_in_a_slot():
    two_restraints = config(ring_4={"enabled": False, "current": {"item": "ring-of-restraint"}})
    two_restraints["paired"] = {"item": "finite-red-beryl-ring"}
    assert "must be a Continuous Ring" in swap.compute(HERO, two_restraints, {"rings": {"restraint": "6"}})["blockers"][0]
    no_host = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                             "candidate": {"item": "giant-fear"}})
    no_host["paired"] = {"item": "infinite-red-beryl-ring"}
    assert "none is left" in swap.compute(HERO, no_host, {"rings": {"restraint": "6"}})["blockers"][0]
    not_a_pair = config(ring_4={"enabled": False, "current": {"item": "ring-of-restraint"}})
    not_a_pair["paired"] = {"item": "risk-taker-ring", "ring_level": 4}
    assert "must be a Ring of Restraint or a Continuous Ring" in swap.compute(HERO, not_a_pair)["blockers"][0]


def test_removing_the_slot_ring_drops_its_paired_ring_and_low_pairs_warn():
    # Swapping your Ring of Restraint for a non-special ring leaves your paired Continuous Ring nowhere to go.
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"}, "candidate": {"item": "giant-fear"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "5"}})
    assert result["ring_settings"] == {"special.restraintRing": "0", "special.continuosRing": "0"}
    # Below Lv. 4 on both, the pair cannot be worn.
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "ring-of-restraint", "ring_level": 2}})
    warnings = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "continuous": "3"}})["warnings"]
    assert any("only worn together when one of them is Lv. 4" in w for w in warnings)


def test_low_rings_in_separate_slots_do_not_warn_about_pairing():
    # Restraint Lv. 2 and Continuous Lv. 3 each in a ring slot of its own: nothing shares a slot.
    cfg = config(ring_1={"enabled": False, "current": {"item": "custom", "scanned_name": "Ring of Restraint"}},
                 ring_4={"enabled": True, "current": {"item": "custom", "scanned_name": "Continuous Ring"},
                         "candidate": {"item": "continuous-ring", "ring_level": 2}})
    warnings = swap.compute(HERO, cfg, {"rings": {"restraint": "2", "continuous": "3"}})["warnings"]
    assert not any("worn together" in w for w in warnings)


def test_item_ids_must_be_text():
    bad_pair = {"slots": {}, "groups": [], "paired": {"item": ["x"]}}
    with pytest.raises(ValueError, match="Invalid paired ring"):
        swap.compute(HERO, bad_pair)
    bad_slot = config(ring_4={"enabled": True, "current": {"item": {"id": 1}}, "candidate": {"item": "giant-fear"}})
    with pytest.raises(ValueError, match="Invalid ring_4 item"):
        swap.compute(HERO, bad_slot)


def test_rentals_carry_their_bundled_icons():
    pieces = swap_service.rentals({"ring_4": {"item": "ring-of-restraint"}})
    assert all(p["icon"] and p["icon"].startswith("/static/items/rental/") for p in pieces)


def test_context_reads_weapon_world_and_ring_levels():
    gear = {"equipment": {"weapon": {"name": "Genesis Lapis"}}}
    user = {"special": {"isReboot": False, "restraintRing": "4", "continuosRing": "0", "weaponRing": "0",
                        "ringOfSum": "0", "riskTaker": "0"}}
    ctx = swap_service.context(gear, user)
    assert ctx["fixed"] == ["Genesis Lapis"] and ctx["interactive"] is True and ctx["rings"]["restraint"] == "4"
    assert swap_service.context({}, {"special": {"isReboot": True}})["interactive"] is False
    # The baseline calculation's own weapon wins over a newer scan; one saved before weapons were kept uses the scan.
    ctx = swap_service.context(gear, user, {"weapon": "AbsoLab Saber"})
    assert ctx["fixed"] == ["AbsoLab Saber"] and ctx["weapon_saved"] is True
    assert swap_service.context(gear, user, {"weapon": None})["fixed"] == []
    ctx = swap_service.context(gear, user, {})
    assert ctx["fixed"] == ["Genesis Lapis"] and ctx["weapon_saved"] is False


def test_swap_simulation_sends_ring_levels_and_force(monkeypatch, inline):
    data = {"class_info": HERO, "history": [baseline()]}
    data["history"][0]["input"]["special"]["restraintRing"] = "0"
    monkeypatch.setattr(profiles, "load", lambda _: copy.deepcopy(data))
    writes, calls = [], []
    monkeypatch.setattr(profiles, "write", lambda identifier, value: writes.append(value))
    monkeypatch.setattr(client, "simulate", lambda payload, event: calls.append(payload) or CASE["calculated"])
    cfg = config(ring_1={"enabled": True, "current": {"item": "giant-fear"},
                         "candidate": {"item": "finite-red-beryl-ring"}},
                 totem_1={"enabled": True, "current": {"item": None}, "candidate": {"item": "arthur-totem"}})
    service.start_swap_simulation("x", {"result_id": "original", "config": cfg})
    sent = calls[0]
    assert sent["simulator"]["restraintRing"] == "4" and sent["userStat"]["special"]["restraintRing"] == "4"
    assert float(sent["userStat"]["stat"]["arcaneForce"]) == float(CASE["user"]["stat"]["arcaneForce"]) + 20
    run = writes[0]["history"][0]["swap_runs"][0]
    assert run["breakdown"]["rings"][0]["after"] == 4 and run["breakdown"]["force"] == {"arcane": 20, "sacred": 10}
    # The saved calculation's own inputs are untouched.
    assert writes[0]["history"][0]["input"]["stat"]["arcaneForce"] == CASE["user"]["stat"]["arcaneForce"]


def test_ring_levels_already_saved_do_not_warn():
    cfg = config(ring_4={"enabled": True, "current": {"item": "ring-of-restraint"},
                         "candidate": {"item": "finite-red-beryl-ring"}})
    result = swap.compute(HERO, cfg, {"rings": {"restraint": "6", "weapon": "4"}})
    assert result["ring_settings"] == {"special.restraintRing": "4"}
    assert not any("Only one active" in w for w in result["warnings"])


def test_force_settings_never_go_below_zero():
    user = {"stat": {"arcaneForce": "10", "authenticForce": "0"}}
    assert swap.force_settings(user, {"arcane": -20, "sacred": 10}) == {"stat.arcaneForce": "0",
                                                                       "stat.authenticForce": "10"}
    assert swap.force_settings(user, {}) == {}


def test_only_one_ring_of_each_special_skill_can_be_worn():
    own = {"rings": {"restraint": "3", "continuous": "4", "risk": "4"}}
    blocked = {
        # A second Ring of Restraint next to your own.
        "restraint": config(ring_1={"enabled": False, "current": {"item": "ring-of-restraint"}},
                            ring_2={"enabled": True, "current": {"item": "giant-fear"},
                                    "candidate": {"item": "ring-of-restraint", "ring_level": 4}}),
        # A rented Restraint (another item of the same type) next to your own.
        "restraint_rental": config(ring_1={"enabled": False, "current": {"item": "ring-of-restraint"}},
                                   ring_2={"enabled": True, "current": {"item": "giant-fear"},
                                           "candidate": {"item": "finite-red-beryl-ring"}}),
        "continuous_rental": config(ring_1={"enabled": False, "current": {"item": "continuous-ring"}},
                                    ring_2={"enabled": True, "current": {"item": "giant-fear"},
                                            "candidate": {"item": "infinite-red-beryl-ring"}}),
        # Not only the pairable rings.
        "risk": config(ring_1={"enabled": False, "current": {"item": "risk-taker-ring"}},
                       ring_2={"enabled": True, "current": {"item": "giant-fear"},
                               "candidate": {"item": "risk-taker-ring", "ring_level": 2}}),
    }
    for name, cfg in blocked.items():
        result = swap.compute(HERO, cfg, own)
        assert any("can be worn, but ring_1 and ring_2" in b for b in result["blockers"]), name
        # The blocker replaces the generic "check that the game allows wearing two" warning.
        assert not any("allows wearing two" in w for w in result["warnings"]), name
    # Two read from the scan are the baseline: no swap adds one, so nothing is refused.
    scanned = config(ring_1={"enabled": False, "current": {"item": "ring-of-restraint"}},
                     ring_2={"enabled": False, "current": {"item": "ring-of-restraint"}},
                     ring_3={"enabled": True, "current": {"item": "giant-fear"}, "candidate": {"item": "whisper-of-the-source"}})
    assert not any("can be worn" in b for b in swap.compute(HERO, scanned, own)["blockers"])


def test_a_slotted_special_ring_has_its_own_level_not_the_higher_one():
    # Lower levels are a fair question too: Continuous Lv. 5 down to Lv. 4.
    cfg = config(ring_1={"enabled": True, "current": {"item": "continuous-ring"},
                         "candidate": {"item": "continuous-ring", "ring_level": 4}})
    assert swap.compute(HERO, cfg, {"rings": {"continuous": "5"}})["ring_settings"] == {"special.continuosRing": "4"}
    # A Risk Taker level in the inputs with no Risk Taker scanned: the one swapped in counts at its own level.
    cfg = config(ring_1={"enabled": True, "current": {"item": "giant-fear"},
                         "candidate": {"item": "risk-taker-ring", "ring_level": 2}})
    assert swap.compute(HERO, cfg, {"rings": {"risk": "5"}})["ring_settings"] == {"special.riskTaker": "2"}
    # The same with a Restraint and no Restraint or Continuous Ring scanned.
    cfg = config(ring_1={"enabled": True, "current": {"item": "giant-fear"},
                         "candidate": {"item": "ring-of-restraint", "ring_level": 3}})
    assert swap.compute(HERO, cfg, {"rings": {"restraint": "5"}})["ring_settings"] == {"special.restraintRing": "3"}


def test_a_swap_is_blocked_when_the_baseline_inputs_lack_a_setting_it_changes():
    cfg = config(ring_1={"enabled": True, "current": {"item": "giant-fear"},
                         "candidate": {"item": "risk-taker-ring", "ring_level": 4}})
    computed = swap.compute(HERO, cfg)
    assert computed["ring_settings"] == {"special.riskTaker": "4"}
    # Saved before the Risk Taker level was an input: Simulate would refuse the setting.
    old = {"stat": {"arcaneForce": "1320"}, "special": {"restraintRing": "4"}}
    assert swap.scenario_blockers(old, computed) == [
        "This calculation was saved without Risk Taker Ring level, which this swap changes. Calculate again, "
        "then pick the new result as the baseline."]
    current = {"stat": {"arcaneForce": "1320"}, "special": {"restraintRing": "4", "riskTaker": "0"}}
    assert swap.scenario_blockers(current, computed) == []
    assert swap.scenario(current, computed) == {"special.riskTaker": "4"}
