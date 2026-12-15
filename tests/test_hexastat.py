import copy
import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest

from hexastat import optimizer as hexa
from scouter import profiles

CASE = json.loads((Path(__file__).parent / "fixtures/boss_cuts.json").read_text(encoding="utf-8"))["cases"][0]
SHADOWER = profiles.class_info("Shadower")
KEYS = hexa.keys()


def core(main, a, b, lv):
    return hexa.make_core((main, a, b), lv)


def request(*cores, defense="380"):
    return {"cores": list(cores), "defense": defense}


def run(*cores, info=SHADOWER, user=None, defense="380"):
    return hexa.optimize(info, user or CASE["user"], CASE["calculated"], request(*cores, defense=defense))


THREE = (
    core("main_stat", "attack", "crit_damage", (5, 6, 9)),
    core("boss_damage", "attack", "crit_damage", (10, 5, 5)),
    core("damage", "ied", "boss_damage", (7, 7, 6)),
)


def test_values_follow_the_user_table():
    value = lambda key, kind, level: hexa.line_value(SHADOWER, key, kind, level)  # noqa: E731
    assert value("crit_damage", "main", 8) == 4.55
    assert value("boss_damage", "main", 10) == 20
    assert value("boss_damage", "additional", 10) == 10
    assert value("damage", "main", 10) == 15
    assert value("attack", "main", 5) == 30
    assert value("ied", "additional", 3) == 3
    assert value("main_stat", "main", 10) == 2000
    assert value("main_stat", "main", 0) == 0
    assert hexa.line_value(profiles.class_info("Xenon"), "main_stat", "main", 10) == 960
    assert hexa.line_value(profiles.class_info("Demon Avenger"), "main_stat", "additional", 2) == 4200


def test_pools_reproduce_scouter_efficiencies():
    co = hexa.coefficients(SHADOWER, CASE["calculated"])
    eff = CASE["calculated"]["specEfficiency"]
    old = [core("damage", "ied", "attack", (1, 0, 0))]
    boss = [core("boss_damage", "ied", "attack", (1, 0, 0))]
    # Damage 0.75% -> Boss 1% is +0.25% in the Damage + Boss pool.
    assert hexa.fd_percent(co, SHADOWER, old, boss, "380") == pytest.approx(eff["dmgeff1"] * 0.25 * 100)
    stat = [core("main_stat", "ied", "attack", (1, 0, 0))]
    damage_only = hexa.fd_percent(co, SHADOWER, old, [core("crit_damage", "ied", "attack", (0, 0, 0))], "380")
    # Pools are linear around the saved calculation: losing 0.75% Damage is -0.75 x dmgeff1.
    expected = (1 + eff["mainStatAbseff1"] * 100) * (1 - eff["dmgeff1"] * 0.75) - 1
    assert hexa.fd_percent(co, SHADOWER, old, stat, "380") == pytest.approx(expected * 100)
    assert damage_only == pytest.approx(-eff["dmgeff1"] * 0.75 * 100)
    ied = [core("ied", "damage", "attack", (0, 1, 0))]
    none = [core("ied", "damage", "attack", (0, 0, 0))]
    for defense, key in (("300", "igreff1"), ("380", "igreff1_380")):
        with_ied = [core("ied", "damage", "attack", (1, 0, 0))]
        gain = hexa.fd_percent(co, SHADOWER, none, with_ied, defense)
        assert gain == pytest.approx(eff[key] * 100)
    assert hexa.fd_percent(co, SHADOWER, ied, ied, "380") == 0


def test_levels_never_change_and_rules_hold():
    result = run(*THREE)
    assert not result["blockers"]
    for before, after in zip(result["current"], result["suggested"]):
        assert hexa.levels(before) == hexa.levels(after)
        assert len(set(hexa.core_stats(after))) == 3
    mains = [c["main"]["stat"] for c in result["suggested"]]
    assert len(set(mains)) == len(mains)


def brute(cores, info=SHADOWER, defense="380"):
    co = hexa.coefficients(info, CASE["calculated"])
    perms = list(itertools.permutations(KEYS, 3))
    best = -math.inf
    for combo in itertools.product(perms, repeat=len(cores)):
        if len({p[0] for p in combo}) < len(combo):
            continue
        layout = [hexa.make_core(p, hexa.levels(c)) for p, c in zip(combo, cores)]
        best = max(best, hexa.fd_percent(co, info, cores, layout, defense))
    return best


@pytest.mark.parametrize(
    "cores",
    [
        (core("crit_damage", "ied", "damage", (4, 3, 2)),),
        (core("damage", "ied", "crit_damage", (10, 5, 5)), core("ied", "damage", "crit_damage", (6, 7, 7))),
        (core("main_stat", "attack", "boss_damage", (2, 9, 9)), core("attack", "main_stat", "ied", (10, 0, 10))),
    ],
)
def test_search_matches_brute_force(cores):
    result = run(*cores)
    assert result["fd_percent"]["380"] == pytest.approx(max(brute(cores), 0), abs=1e-9)


# Heavy additional lines: without the cap the best layout puts one stat on all three additionals.
CAPPED = (
    core("boss_damage", "crit_damage", "attack", (1, 9, 9)),
    core("ied", "main_stat", "crit_damage", (1, 9, 9)),
    core("damage", "attack", "main_stat", (1, 9, 9)),
)


def test_the_cap_of_two_additional_uses_changes_the_answer(monkeypatch):
    capped = run(*CAPPED)["fd_percent"]["380"]
    monkeypatch.setitem(hexa.table(), "max_additional_uses", 3)
    uncapped = run(*CAPPED)
    extras = [line["stat"] for c in uncapped["suggested"] for line in c["additional"]]
    assert max(extras.count(k) for k in extras) == 3 and uncapped["fd_percent"]["380"] > capped + 0.1


def brute_three(cores, info=SHADOWER, defense="380"):
    """Every combination of three cores at once, rules applied as masks: no head/grid split."""
    co = hexa.coefficients(info, CASE["calculated"])
    perms = list(itertools.permutations(KEYS, 3))
    index = {k: i for i, k in enumerate(KEYS)}
    vecs = [np.array([hexa.vector(info, p, hexa.levels(c)) for p in perms]) for c in cores]
    mains = np.array([index[p[0]] for p in perms])
    adds = np.zeros((len(perms), len(KEYS)), dtype=np.int8)
    for j, p in enumerate(perms):
        adds[j, [index[p[1]], index[p[2]]]] = 1
    a, b, c = (slice(None), None, None), (None, slice(None), None), (None, None, slice(None))
    ok = (mains[a] != mains[b]) & (mains[a] != mains[c]) & (mains[b] != mains[c])
    ok &= ((adds[a] + adds[b] + adds[c]) <= 2).all(-1)
    total = vecs[0][a] + vecs[1][b] + vecs[2][c]
    scores = np.where(ok, hexa.log_ratio(co, defense, hexa.total_vector(info, cores), total), -np.inf)
    return float(np.expm1(scores.max()) * 100)


@pytest.mark.parametrize(
    "cores",
    [
        THREE,
        CAPPED,
    ],
)
def test_three_core_search_matches_brute_force_with_the_additional_cap(cores):
    result = run(*cores)
    assert result["fd_percent"]["380"] == pytest.approx(max(brute_three(cores), 0), abs=1e-9)
    extras = [line["stat"] for c in result["suggested"] for line in c["additional"]]
    assert max(extras.count(k) for k in extras) <= 2


def test_boss_can_be_main_of_only_one_core_even_when_best_for_all():
    cores = [core("damage", "ied", "crit_damage", (10, 5, 5)) for _ in range(3)]
    cores = [core(m, a, b, (10, 5, 5)) for m, a, b in
             (("damage", "ied", "crit_damage"), ("ied", "damage", "crit_damage"), ("crit_damage", "ied", "damage"))]
    result = run(*cores)
    mains = [c["main"]["stat"] for c in result["suggested"]]
    assert mains.count("boss_damage") == 1 and len(set(mains)) == 3


def test_additional_stats_repeat_across_cores_and_main_can_be_additional_elsewhere():
    result = run(*THREE)
    extras = [line["stat"] for c in result["suggested"] for line in c["additional"]]
    mains = {c["main"]["stat"] for c in result["suggested"]}
    assert len(extras) > len(set(extras))
    assert mains & set(extras)


def test_equal_additional_levels_make_order_irrelevant():
    co = hexa.coefficients(SHADOWER, CASE["calculated"])
    a = [core("boss_damage", "attack", "crit_damage", (10, 5, 5))]
    b = [core("boss_damage", "crit_damage", "attack", (10, 5, 5))]
    assert hexa.fd_percent(co, SHADOWER, a, b, "380") == pytest.approx(0, abs=1e-12)



def test_running_on_the_suggestion_is_already_optimized_and_ties_keep_current():
    best = run(*THREE)["suggested"]
    again = run(*best)
    assert again["already_optimized"] and again["suggested"] == best
    assert again["fd_percent"]["380"] == 0
    # Swapping two equal-level additionals is a tie, so the current order stays.
    swapped = [hexa.make_core((c["main"]["stat"], c["additional"][1]["stat"], c["additional"][0]["stat"]),
                              hexa.levels(c)) for c in best]
    tie = run(*swapped)
    for before, after, lv in zip(swapped, tie["suggested"], (hexa.levels(c) for c in best)):
        if lv[1] == lv[2]:
            assert hexa.core_stats(after) == hexa.core_stats(before)


@pytest.mark.parametrize(
    "cores, message",
    [
        ([], "1 to 3"),
        ([core("ied", "ied", "attack", (1, 1, 1))], "more than once"),
        ([core("ied", "damage", "attack", (10, 10, 1))], "more than 20 points"),
        ([core("ied", "damage", "attack", (11, 0, 0))], "0 to 10"),
        ([core("ied", "damage", "attack", (1.5, 0, 0))], "0 to 10"),
        ([core("ied", "damage", "attack", (True, 0, 0))], "0 to 10"),
        ([core("hp", "damage", "attack", (1, 0, 0))], "unsupported stat"),
        ([core("ied", "damage", "attack", (1, 0, 0)), core("ied", "boss_damage", "attack", (1, 0, 0))],
         "main line of only one core"),
        ([core(m, "crit_damage", "attack", (1, 0, 0)) for m in ("ied", "damage", "boss_damage")],
         "Critical Damage can be an additional line on at most 2 cores"),
        ([core("ied", "damage", "attack", (1, 0, 0))] * 4, "1 to 3"),
    ],
)
def test_invalid_cores_are_rejected(cores, message):
    with pytest.raises(ValueError, match=message):
        hexa.clean(request(*cores))


def test_bad_defense_is_rejected():
    with pytest.raises(ValueError, match="300 or 380"):
        hexa.clean(request(THREE[0], defense="200"))


def test_cores_beyond_the_scan_are_blocked():
    user = copy.deepcopy(CASE["user"])
    user["stat"]["bossDmg"] = "5"
    result = run(core("boss_damage", "damage", "attack", (10, 5, 5)), user=user)
    assert any("Boss Damage (+20)" in b for b in result["blockers"])
    assert "suggested" not in result


def test_apply_round_trips_and_swaps_fields():
    user = CASE["user"]
    assert hexa.apply(SHADOWER, user, list(THREE), list(THREE)) == user
    current = [core("main_stat", "ied", "crit_damage", (10, 5, 5))]
    suggested = [core("boss_damage", "main_stat", "attack", (10, 5, 5))]
    out = hexa.apply(SHADOWER, user, current, suggested)["stat"]
    assert float(out["mainStatAbs"]) == pytest.approx(float(user["stat"]["mainStatAbs"]) - 2000 + 500)
    assert float(out["bossDmg"]) == pytest.approx(float(user["stat"]["bossDmg"]) + 20)
    assert float(out["atkBase"]) == pytest.approx(float(user["stat"]["atkBase"]) + 25)
    assert float(out["criticalDmg"]) == pytest.approx(float(user["stat"]["criticalDmg"]) - 1.75)
    # IED stacks multiplicatively: 5% of HEXA IED leaves the rest at 1 - (1 - scanned) / 0.95.
    scanned = float(user["stat"]["ignoreDef"])
    assert float(out["ignoreDef"]) == pytest.approx(100 - (100 - scanned) / 0.95)
    assert out["dmg"] == user["stat"]["dmg"]
    back = hexa.apply(SHADOWER, {**user, "stat": out}, suggested, current)["stat"]
    for field in ("mainStatAbs", "bossDmg", "atkBase", "criticalDmg", "ignoreDef"):
        assert float(back[field]) == pytest.approx(float(user["stat"][field]))


def test_xenon_main_stat_raises_str_dex_and_luk():
    xenon = profiles.class_info("Xenon")
    assert hexa.stat_fields(xenon) == ["mainStatAbs", "subStatAbs", "ssubStatAbs"]
    co = hexa.coefficients(xenon, CASE["calculated"])
    eff = CASE["calculated"]["specEfficiency"]
    assert co["main_stat"] == pytest.approx(eff["mainStatAbseff1"] + eff["subStatAbseff1"] + eff["ssubStatAbseff1"])
    out = hexa.apply(xenon, CASE["user"], [core("ied", "main_stat", "attack", (0, 1, 0))],
                     [core("ied", "damage", "attack", (0, 1, 0))])["stat"]
    for field in ("mainStatAbs", "subStatAbs", "ssubStatAbs"):
        assert float(out[field]) == pytest.approx(float(CASE["user"]["stat"][field]) - 48)


def test_demon_avenger_main_stat_lines_stay_put():
    avenger = profiles.class_info("Demon Avenger")
    assert hexa.pinned(avenger) == {"main_stat"} and "Max HP" in hexa.note(avenger)
    cores = (core("main_stat", "attack", "crit_damage", (10, 5, 5)), core("damage", "ied", "attack", (7, 7, 6)))
    result = run(*cores, info=avenger)
    assert result["suggested"][0]["main"]["stat"] == "main_stat"
    assert all(line["stat"] != "main_stat" for line in hexa.lines(result["suggested"][1]))
    assert hexa.stat_fields(avenger) == []


def test_apply_explains_a_blank_scanned_field():
    user = copy.deepcopy(CASE["user"])
    user["stat"]["bossDmg"] = ""
    before = [core("crit_damage", "attack", "ied", (5, 5, 5))]
    after = [core("boss_damage", "attack", "ied", (5, 5, 5))]
    with pytest.raises(ValueError, match="no bossDmg value"):
        hexa.apply(SHADOWER, user, before, after)
    user["stat"]["ignoreDef"] = None
    with pytest.raises(ValueError, match="no ignoreDef value"):
        hexa.apply(SHADOWER, user, [core("crit_damage", "attack", "ied", (5, 5, 5))],
                   [core("crit_damage", "attack", "damage", (5, 5, 5))])


def test_a_gain_too_small_to_confirm_is_still_suggested_with_a_note(monkeypatch):
    found = run(*THREE)
    assert found["warnings"] == []
    monkeypatch.setattr(hexa.hyper, "MIN_GAIN", found["fd_percent"]["380"] + 0.001)
    result = run(*THREE)
    assert not result["already_optimized"] and result["suggested"] == found["suggested"]
    assert result["fd_percent"] == found["fd_percent"]
    assert len(result["warnings"]) == 1 and "too small for MapleScouter to confirm" in result["warnings"][0]


def test_a_gain_that_would_show_as_zero_is_already_optimized(monkeypatch):
    # A verified run once came back -0.005% for a +0.0005% local estimate: MapleScouter's rounding.
    monkeypatch.setattr(hexa.hyper, "SHOWN_GAIN", run(*THREE)["fd_percent"]["380"] + 0.001)
    result = run(*THREE)
    assert result["already_optimized"] and result["suggested"] == result["current"]
    assert not any(result["changed"]) and result["fd_percent"]["380"] == 0 and result["warnings"] == []



def test_rule_messages_use_the_class_label():
    three = request(*(core(m, "main_stat", "attack", (1, 0, 0)) for m in ("ied", "damage", "boss_damage")))
    with pytest.raises(ValueError, match=r"^All Stats \(STR, DEX, LUK\) can be an additional line"):
        hexa.clean(three, profiles.class_info("Xenon"))
    with pytest.raises(ValueError, match=r"^Main Stat \(LUK\) can be"):
        hexa.clean(three, SHADOWER)
    with pytest.raises(ValueError, match=r"^Main Stat can be"):
        hexa.clean(three)


def test_the_stat_dropdown_order():
    # The order the tab's stat dropdowns list them in (they follow the table).
    assert [s["key"] for s in hexa.class_stats(SHADOWER)] == [
        "crit_damage", "boss_damage", "ied", "damage", "attack", "main_stat"]
