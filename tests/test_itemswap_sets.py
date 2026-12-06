import pytest

from itemswap import catalog, sets, swap
from scouter import profiles

HERO = profiles.class_info("Hero")
BISHOP = profiles.class_info("Bishop")

PITCHED = {"ring_1": "giant-fear", "face": "lotus-mark", "eye": "damien-eye", "pendant_1": "hilla-pendant",
           "earring": "commander-force-earrings", "belt": "fantasy-belt", "badge": "genesis-badge",
           "heart": "complete-under-control", "emblem": "warrior:mithra-rage-warrior", "pocket": "will-red-book"}
ETERNAL = {"hat": "warrior:eternal-warrior-hat", "top": "warrior:eternal-warrior-top",
           "bottom": "warrior:eternal-warrior-bottom"}
ARCANE = {"shoulder": "warrior:acs-shoulder", "cape": "warrior:acs-cape", "gloves": "warrior:acs-gloves",
          "shoes": "warrior:acs-shoes"}


def worn(items, swaps=None):
    """Slots wearing `items`; `swaps` maps slot -> candidate item id (or a side dict) for enabled swaps."""
    slots = {slot: {"enabled": False, "current": {"item": item}, "candidate": {}} for slot, item in items.items()}
    for slot, candidate in (swaps or {}).items():
        entry = slots.setdefault(slot, {"enabled": False, "current": {"item": None}, "candidate": {}})
        entry["candidate"] = candidate if isinstance(candidate, dict) else {"item": candidate}
        entry["enabled"] = True
    return slots


def row(rows, set_id):
    return next((r for r in rows if r["id"] == set_id), None)


def test_every_tracked_catalog_set_label_has_a_set_effect_entry():
    labels = {entry["catalog_label"] for entry in sets.table()["sets"]}
    for item in catalog.database()["items"]:
        if item.get("set_label") in labels:
            assert sets.sets_of([], item["set_label"]), item["id"]
    assert {"Boss Accessory", "Pitched Boss", "Dawn Boss", "Brilliant Boss", "Superior Gollux", "Reinforced Gollux",
            "Root Abyss", "AbsoLab", "Arcane Umbra", "Eternal", "Red Beryl", "Red Beryl Totem",
            "Afterlands Souvenir", "Guild Castle Brooch", "Antique Totem"} == labels


def test_pitched_four_to_five_adds_only_the_five_piece_bonus():
    items = dict(list(PITCHED.items())[:4])
    rows = sets.effects(HERO, worn(items, {"earring": "commander-force-earrings"}))
    assert row(rows, "pitched_boss") == {"set": "Pitched Boss", "id": "pitched_boss", "before": 4, "after": 5,
                                         "delta": {"mainStat": 15, "subStat": 15, "atk": 15, "bossDmg": 10}}


def test_set_ied_stacks_multiplicatively_and_reverses():
    items = dict(list(PITCHED.items())[:6])
    gain = sets.bonus(sets.table()["sets"][1], 6, HERO)
    assert gain["ignoreGuard"] == pytest.approx(19)
    rows = sets.effects(HERO, worn(items, {"pendant_1": "dom-pendant", "ring_1": "whisper-of-the-source"}))
    # 6 -> 4 pieces drops the 5- and 6-piece rows: the 6-piece 10% IED source is removed.
    assert row(rows, "pitched_boss")["delta"] == {"mainStat": -30, "subStat": -30, "atk": -30, "bossDmg": -10,
                                                  "ignoreGuard": pytest.approx(-11.111111)}


def test_boss_accessory_counts_odd_tiers_only():
    ba = next(e for e in sets.table()["sets"] if e["id"] == "boss_accessory")
    assert sets.bonus(ba, 2, HERO) == {}
    assert sets.bonus(ba, 4, HERO) == sets.bonus(ba, 3, HERO) == {"mainStat": 10, "subStat": 10, "atk": 5}
    assert sets.bonus(ba, 9, HERO)["bossDmg"] == 10
    assert sets.bonus(ba, 12, HERO) == sets.bonus(ba, 9, HERO)


def test_two_different_rings_of_one_set_are_two_pieces():
    rows = sets.effects(HERO, worn({"ring_1": "whisper-of-the-source"}, {"ring_2": "entrancing-nightmare"}))
    assert row(rows, "brilliant_boss")["after"] == 2


def test_scanned_piece_missing_from_the_catalog_counts_by_name():
    slots = worn({"eye": "papulatus-mark", "ring_1": "guardian-angel-ring"})
    slots["pendant_1"] = {"enabled": False, "current": {"item": "custom", "scanned_name": "Horntail Necklace",
                                                        "unlisted": True}, "candidate": {}}
    slots["face"] = {"enabled": True, "current": {"item": None}, "candidate": {"item": "lotus-mark"}}
    assert sets.count([sets._piece(e["current"]) for e in slots.values()]) == {"boss_accessory": 3}
    # Brilliant's eye is not in the catalog: the scanned name alone still finds the set.
    assert sets.sets_of(["Sanguinary Spirit"]) == ["brilliant_boss"]


def test_full_red_beryl_rental_and_totem_set():
    rental = {"face": "red-beryl-face", "eye": "red-beryl-eye", "earring": "red-beryl-earrings",
              "pendant_2": "red-beryl-pendant", "belt": "red-beryl-belt", "totem_1": "arthur-totem",
              "totem_2": "flash-totem", "totem_3": "red-beryl-totem"}
    rows = sets.effects(HERO, worn({}, rental))
    assert row(rows, "red_beryl")["delta"] == {"mainStat": 45, "subStat": 45, "atk": 45, "bossDmg": 20}
    assert row(rows, "red_beryl_totem")["delta"] == {"atk": 15}


def test_partial_rentals():
    # One piece: no Red Beryl set, but the Pitched face it replaces drops Pitched from 2 to 1 pieces.
    rows = sets.effects(HERO, worn({"face": "lotus-mark", "eye": "damien-eye"}, {"face": "red-beryl-face"}))
    assert row(rows, "red_beryl")["delta"] == {}
    assert row(rows, "pitched_boss")["delta"] == {"mainStat": -10, "subStat": -10, "atk": -10, "bossDmg": -10}
    rows = sets.effects(HERO, worn({}, {"face": "red-beryl-face", "belt": "red-beryl-belt"}))
    assert row(rows, "red_beryl")["delta"] == {"mainStat": 10, "subStat": 10, "atk": 10, "bossDmg": 10}
    rows = sets.effects(HERO, worn({}, {"totem_1": "arthur-totem", "totem_2": "flash-totem"}))
    assert row(rows, "red_beryl_totem")["delta"] == {}


def test_genesis_weapon_is_an_eternal_piece_and_lucky_for_other_armor_sets():
    genesis = ["Genesis Lapis"]
    counts = sets.count([sets._piece({"item": i}) for i in {**ETERNAL, **ARCANE}.values()]
                        + [(catalog.normalize(genesis[0]), sets.sets_of(genesis, weapon=True), True, None)])
    assert counts == {"eternal": 4, "arcane_umbra": 5}
    rows = sets.effects(HERO, worn({**ETERNAL, **ARCANE}, {"cape": "warrior:eternal-warrior-cape"}), genesis)
    # Arcane 4 real + lucky = 5 -> 3 real + lucky = 4; Eternal 4 -> 5.
    assert (row(rows, "arcane_umbra")["before"], row(rows, "arcane_umbra")["after"]) == (5, 4)
    assert (row(rows, "eternal")["before"], row(rows, "eternal")["after"]) == (4, 5)


def test_genesis_weapon_with_one_eternal_piece_is_a_two_set():
    rows = sets.effects(HERO, worn({}, {"hat": "warrior:eternal-warrior-hat"}), ["Genesis Lapis"])
    assert row(rows, "eternal") == {"set": "Eternal", "id": "eternal", "before": 1, "after": 2,
                                    "delta": {"atk": 40, "bossDmg": 10}}
    assert sets.count([(catalog.normalize("Genesis Lapis"), ["eternal"], True, None)]) == {"eternal": 1}


def test_lucky_needs_three_real_pieces():
    two = [sets._piece({"item": i}) for i in list(ARCANE.values())[:2]]
    lucky = ("weapon", [], True, None)
    assert sets.count(two + [lucky]) == {"arcane_umbra": 2}
    assert sets.count(two + [sets._piece({"item": "warrior:acs-shoes"}), lucky]) == {"arcane_umbra": 4}


def test_lucky_item_scroll_checkbox_counts_like_a_lucky_weapon():
    pieces = [sets._piece({"item": i}) for i in ARCANE.values()] + [sets._piece({"item": "lotus-mark", "lucky": True})]
    assert sets.count(pieces)["arcane_umbra"] == 5


def test_genesis_badge_is_pitched_not_eternal():
    assert sets._piece({"item": "genesis-badge"})[1] == ["pitched_boss"]
    assert sets.sets_of(["Genesis Badge"]) == ["pitched_boss"]


def test_destiny_weapon_counts_as_eternal_and_lucky():
    rows = sets.effects(HERO, worn(ARCANE | {"hat": "warrior:eternal-warrior-hat"},
                                   {"top": "warrior:eternal-warrior-top"}), ["Destiny Lapis"])
    assert (row(rows, "eternal")["before"], row(rows, "eternal")["after"]) == (2, 3)
    assert sets.count([(catalog.normalize("Destiny Lapis"), sets.sets_of(["Destiny Lapis"], weapon=True), True, None)]
                      + [sets._piece({"item": i}) for i in ARCANE.values()])["arcane_umbra"] == 5


def test_root_abyss_two_set_stats_follow_the_job():
    ra = next(e for e in sets.table()["sets"] if e["id"] == "root_abyss")
    assert sets.bonus(ra, 2, HERO, "warrior") == {"mainStat": 20, "subStat": 20}
    assert sets.bonus(ra, 2, BISHOP, "magician") == {"mainStat": 20, "subStat": 20}
    assert sets.bonus(ra, 4, HERO, "warrior") == {"mainStat": 20, "subStat": 20, "atk": 50, "bossDmg": 30}


def test_scanned_overall_counts_as_one_piece():
    side = {"item": "custom", "scanned_name": "AbsoLab Knight Suit"}
    assert sets._piece(side)[1] == ["absolab"]
    assert sets._piece(side, "top")[1] == ["absolab"]
    assert sets.count([sets._piece(side), sets._piece({"item": "warrior:abs-cape"})]) == {"absolab": 2}


@pytest.mark.parametrize("item", ["warrior:eternal-time-emblem", "thief:abs-katara", "thief:acs-katara",
                                  "magician:abs-fan", "magician:acs-fan"])
def test_set_prefixes_outside_armor_slots_are_not_set_pieces(item):
    assert sets._piece({"item": item})[1] == []


def test_scanned_eternal_time_emblem_is_not_an_eternal_piece():
    emblem = {"item": "custom", "scanned_name": "Eternal Time Emblem"}
    assert sets._piece(emblem, "emblem")[1] == []
    rows = sets.effects(HERO, worn(ETERNAL, {"emblem": {"item": "warrior:gold-maple-leaf-emblem"}})
                        | {"emblem": {"enabled": True, "current": emblem,
                                      "candidate": {"item": "warrior:gold-maple-leaf-emblem"}}})
    assert row(rows, "eternal") is None


def test_genesis_weapon_counts_once_toward_eternal_even_as_a_lucky_item():
    # Three Eternal armor pieces and a Genesis weapon are 4 Eternal pieces, never 5.
    rows = sets.effects(HERO, worn(dict(list(ETERNAL.items())[:2]), {"bottom": ETERNAL["bottom"]}), ["Genesis Lapis"])
    assert (row(rows, "eternal")["before"], row(rows, "eternal")["after"]) == (3, 4)


def test_scanned_root_abyss_job_stats_follow_the_piece_for_xenon():
    xenon = profiles.class_info("Xenon")
    pirate = {"hat": {"enabled": False, "current": {"item": "custom", "scanned_name": "Royal Wanderer Hat"},
                      "candidate": {}},
              "top": {"enabled": True, "current": {"item": None},
                      "candidate": {"item": "custom", "scanned_name": "Eagle Eye Wanderer Coat"}}}
    assert sets._piece(pirate["hat"]["current"], "hat")[3] == "pirate"
    thief = {**pirate, "hat": {**pirate["hat"], "current": {"item": "custom", "scanned_name": "Royal Assassin Hood"}},
             "top": {**pirate["top"], "candidate": {"item": "custom", "scanned_name": "Eagle Eye Assassin Shirt"}}}
    ra = next(e for e in sets.table()["sets"] if e["id"] == "root_abyss")
    assert row(sets.effects(xenon, pirate), "root_abyss")["delta"] == sets.bonus(ra, 2, xenon, "pirate")
    assert row(sets.effects(xenon, thief), "root_abyss")["delta"] == sets.bonus(ra, 2, xenon, "thief")
    assert sets.bonus(ra, 2, xenon, "pirate") != sets.bonus(ra, 2, xenon, "thief")


def test_gollux_tiers_count_separately():
    sg = next(e for e in sets.table()["sets"] if e["id"] == "superior_gollux")
    assert sets.bonus(sg, 4, HERO)["ignoreGuard"] == 30
    rows = sets.effects(HERO, worn({"ring_1": "superior-gollux-ring", "belt": "superior-gollux-belt"},
                                   {"ring_2": "reinforced-gollux-ring"}))
    assert row(rows, "reinforced_gollux")["after"] == 1
    assert row(rows, "superior_gollux") is None


def test_compute_adds_set_effects_to_the_delta_and_keeps_untracked_sets_as_hints():
    result = swap.compute(HERO, {"slots": worn({"face": "lotus-mark", "eye": "damien-eye"},
                                               {"face": "red-beryl-face"}), "groups": []})
    assert result["set_total"] == {"mainStat": -10, "subStat": -10, "atk": -10, "bossDmg": -10}
    face = result["slots"]["face"]["delta"]
    assert result["delta"]["bossDmg"] == pytest.approx(face.get("bossDmg", 0) - 10)
    assert result["set_hint"] == []
