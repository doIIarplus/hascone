"""Lethe's Dominiums are known to the flame catalog, and the link scan knows Lethe's own link."""

import pytest

from flaming import item_database
from scouter.link_scan import link_name


@pytest.mark.parametrize("name, level, attack, magic", [
    ("Fafnir Edict", 150, 119, 201),
    ("AbsoLab Treatise", 160, 143, 241),
    ("Arcane Umbra Dictio", 200, 206, 347),
    ("Genesis Dominium", 200, 237, 400),
    ("Destiny Dominium", 250, 260, 439),
])
def test_dominiums_have_flame_data(name, level, attack, magic):
    item = item_database.lookup(name, "weapon")
    assert (item["level"], item["base_attack"], item["base_magic_attack"]) == (level, attack, magic)
    lines = item_database.line_table(item)
    # Flames use Magic ATT for a magician weapon, as for Lynn's equal-attack Memorial Staff.
    if level < 250:
        sibling = {"Fafnir Edict": "Fafnir", "AbsoLab Treatise": "AbsoLab",
                   "Arcane Umbra Dictio": "Arcane Umbra", "Genesis Dominium": "Genesis"}[name]
        assert lines == item_database.line_table(item_database.lookup(f"{sibling} Memorial Staff", "weapon"))
    assert lines


@pytest.mark.parametrize("name, level, magic, advantaged", [
    ("Utgard Decree", 140, 153, False),
    ("Dragon Tail Decree", 140, 161, True),
    ("Meister Decree", 145, 186, True),
    ("Commerci Dominium", 150, 164, False),
    ("Ame-no-Uzume's Dominium", 150, 185, False),
    ("Sweetwater Dominium", 160, 208, False),
    ("Terminus Dominium", 160, 213, False),
    ("Ame-no-Uzume's Lupine Dominium", 160, 241, True),
    ("Challenger's Treatise", 160, 241, True),
])
def test_other_dominiums_have_flame_data(name, level, magic, advantaged):
    item = item_database.lookup(name, "weapon")
    assert (item["level"], item["base_magic_attack"], item["flame_advantaged"]) == (level, magic, advantaged)
    assert item_database.line_table(item)


def test_link_scan_knows_lethes_own_link():
    assert link_name("Covenant") == "Covenant"
