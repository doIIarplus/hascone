import copy
import itertools
import math

import numpy as np
import pytest
from test_hyperstats import CASE, SHADOWER, SPREAD, at_level, levels

from hyperstats import optimizer as hyper
from scouter import profiles

BISHOP = profiles.class_info("Bishop")
MERCEDES = profiles.class_info("Mercedes")
XENON = profiles.class_info("Xenon")
LEGION = hyper.legion_stats()
KEEP_ALL = list(hyper.stats())
EFF = CASE["calculated"]["specEfficiency"]


def board(**points):
    return {key: points.get(key, 0) for key in LEGION}


def legion(points, lock=(), enabled=True, **current):
    return {"enabled": enabled, "points": points, "levels": board(**current), "lock": list(lock)}


def all_but(*free):
    return [key for key in LEGION if key not in free]


def scan(level=280, **stat):
    user = at_level(level)
    user["stat"].update({key: str(value) for key, value in stat.items()})
    return user


def calculated(**efficiencies):
    result = copy.deepcopy(CASE["calculated"])
    result["specEfficiency"].update(efficiencies)
    return result


def run(board_, info=SHADOWER, user=None, calc=None, keep=(), crit=100, defense="380", **hyper_levels):
    request = {
        "levels": levels(**hyper_levels),
        "keep": list(keep),
        "crit_rate": crit,
        "defense": defense,
        "legion": board_,
    }
    return hyper.optimize(info, user or scan(), calc or CASE["calculated"], request)


def suggested(result):
    """(hyper levels, Legion levels) that aren't 0."""
    side = result["suggested"]
    return tuple({k: v for k, v in found.items() if v} for found in (side["levels"], side["legion"]["levels"]))


def crit_of(side):
    return hyper.value(hyper.stats()["crit_rate"], side["levels"]["crit_rate"]) + side["legion"]["levels"]["crit_rate"]


def test_the_board_is_listed_in_the_in_game_order():
    table = hyper.legion_table()
    labels = [s["label"] for s in table["stats"]]
    assert [labels[n : n + 4] for n in range(0, 16, 4)] == [
        ["STR", "DEX", "INT", "LUK"],
        ["Attack Power", "Magic ATT", "Max HP", "Max MP"],
        ["Critical Damage", "Boss Damage", "Ignore Defense", "Critical Rate"],
        ["Buff Duration", "Normal Enemy Damage", "EXP Obtained", "Status Resistance"],
    ]
    assert sum(s["max"] for s in table["stats"]) == table["max_points"] == 440


# Results of the optimizer as it was before Legion stats.
@pytest.mark.parametrize(
    ("name", "keep", "crit", "expected", "fd"),
    [
        (
            "Shadower", ["crit_rate"], 100,
            dict(str=1, dex=1, luk=4, crit_rate=5, crit_damage=11, ied=12, damage=12, boss_damage=15, attack=5),
            5.518944804858483,
        ),
        (
            "Shadower", [], 104,
            dict(str=2, dex=1, luk=3, crit_rate=1, crit_damage=11, ied=11, damage=13, boss_damage=15, attack=6),
            5.675501792527604,
        ),
        (
            "Bowmaster", [], 120,
            dict(dex=3, crit_damage=12, ied=12, damage=13, boss_damage=14, attack=5),
            6.2476772221093935,
        ),
    ],
)
def test_with_legion_off_the_suggestion_is_what_it_always_was(name, keep, crit, expected, fd):
    request = {"levels": levels(**SPREAD), "keep": keep, "crit_rate": crit, "defense": "380"}
    off = legion(50, enabled=False, crit_rate=40, boss_damage=10)
    for extra in ({}, {"legion": None}, {"legion": off}):
        result = hyper.optimize(profiles.class_info(name), CASE["user"], CASE["calculated"], {**request, **extra})
        assert result["suggested"]["levels"] == levels(**expected)
        assert result["fd_percent"]["380"] == pytest.approx(fd, abs=1e-12)
        assert "legion" not in result["current"] and "legion" not in result["suggested"]
        assert "legion_budget" not in result


def test_a_fully_locked_board_leaves_the_hyper_suggestion_alone():
    held = dict(boss_damage=20, crit_damage=20, crit_rate=5)
    result = run(legion(60, lock=LEGION, **held), **SPREAD)
    plain = run(legion(0, enabled=False), **SPREAD)
    assert result["suggested"]["levels"] == plain["suggested"]["levels"]
    assert result["suggested"]["legion"] == {"levels": board(**held), "cost": 45}
    assert result["legion_budget"] == 60


# A small problem in both budgets, with Critical Rate and IED on both sides.
SMALL_HYPER = ("crit_rate", "crit_damage", "ied")
SMALL_LEGION = ("luk", "boss_damage", "ied", "crit_rate")


@pytest.mark.parametrize(("level", "points", "crit"), [(152, 12, 97), (156, 9, 94), (158, 8, 100), (160, 6, 91)])
def test_the_joint_search_matches_brute_force(level, points, crit):
    budget = hyper.total_points(level)
    result = run(
        legion(points, lock=all_but(*SMALL_LEGION)),
        user=scan(level),
        keep=[k for k in KEEP_ALL if k not in SMALL_HYPER],
        crit=crit,
    )
    co = hyper.coefficients(SHADOWER, CASE["calculated"], True)
    none = hyper.merged(levels(), board())
    boards = [b for b in itertools.product(*(range(points + 1) for _ in SMALL_LEGION)) if sum(b) <= points]
    best = -math.inf
    for combo in itertools.product(range(16), repeat=3):
        picked = dict(zip(SMALL_HYPER, combo))
        if hyper.spent(picked) > budget:
            continue
        for points_ in boards:
            held = dict(zip(SMALL_LEGION, points_))
            if crit + hyper.value(hyper.stats()["crit_rate"], picked["crit_rate"]) + held["crit_rate"] < 100:
                continue
            # Only boards that use every point can be best, so the rest are skipped.
            if sum(points_) == points:
                best = max(
                    best, hyper.fd_percent(co, none, hyper.merged(levels(**picked), board(**held)), "380")
                )
    assert result["fd_percent"]["380"] == pytest.approx(best, abs=1e-6) and best > 0


def problem(info, crit, level, points, calc=None):
    """`search`'s input with everything free and nothing spent yet."""
    current = hyper.merged(levels(), board())
    budgets = hyper.total_points(level), points
    floors = hyper._crit_floors(hyper._crit_levels(current, set(), budgets), crit)
    co = hyper.coefficients(info, calc or CASE["calculated"], True)
    return (*hyper._problem(co, current, set(), "380", floors), *budgets)


@pytest.mark.parametrize("info", [SHADOWER, MERCEDES], ids=lambda info: info["name"])
@pytest.mark.parametrize(("level", "points", "crit"), [(220, 30, 95), (260, 80, 90), (280, 170, 85), (300, 230, 80)])
def test_the_suggestion_is_within_0_005_percent_of_the_upper_bound(info, level, points, crit):
    _, score, bound = hyper.search(*problem(info, crit, level, points))
    assert 0 <= (math.exp(bound - score) - 1) * 100 < 0.005


def exact(shared, branches, hyper_budget, legion_budget):
    """The best score by dynamic programming over both budgets at once: slow, with nothing approximated."""
    start = np.full((hyper_budget + 1, legion_budget + 1), -np.inf)
    start[0, 0] = 0
    for c in shared:
        start = exact_step(start, c)
    return max(float(exact_step(start, branch).max()) for branch in branches)


def exact_step(table, choices):
    new = np.full_like(table, -np.inf)
    rows, columns = table.shape
    for i, cost in enumerate(choices.hyper.tolist()):
        for j, points in enumerate(choices.legion.tolist()):
            if cost < rows and points < columns:
                target = new[cost:, points:]
                np.maximum(target, table[: rows - cost, : columns - points] + choices.score[i, j], out=target)
    return new


@pytest.mark.parametrize(("name", "level", "points", "crit"), [("Hero", 200, 40, 80), ("Bowmaster", 200, 30, 90)])
def test_the_suggestion_is_the_exact_optimum_of_the_whole_problem(name, level, points, crit):
    args = problem(profiles.class_info(name), crit, level, points)
    _, score, bound = hyper.search(*args)
    assert exact(*args) == pytest.approx(score, abs=1e-8)
    assert bound >= score


def test_uneven_options_are_still_solved_exactly():
    # Few, lumpy options leave a wide gap under the upper bound, which the priced search alone can't close.
    rng = np.random.default_rng(5)

    def pool():
        rows, columns = np.arange(4) * rng.integers(3, 9), np.arange(4) * rng.integers(2, 7)
        gains = np.add.outer(np.cumsum(rng.random(4)), np.cumsum(rng.random(4))) * rng.uniform(0.8, 1.2, (4, 4))
        return hyper.Choices(rows, columns, gains / 100, [{n: 0} for n in range(4)], [{n: 0} for n in range(4)])

    for _ in range(60):
        args = [pool() for _ in range(4)], [pool() for _ in range(2)], 40, 25
        _, score, bound = hyper.search(*args)
        assert score == pytest.approx(exact(*args), abs=1e-9)
        assert score <= bound <= score + hyper.CLOSE + 1e-9


def test_points_stay_within_both_budgets_and_locked_stats_stay():
    held = dict(exp=10, hp=5, boss_damage=3)
    result = run(legion(120, lock=held, **held), keep=["status_resistance"], **SPREAD)
    assert result["suggested"]["cost"] <= result["budget"] == 1347
    assert result["suggested"]["legion"]["cost"] <= result["legion_budget"] == 120
    assert {k: result["suggested"]["legion"]["levels"][k] for k in held} == held
    assert result["suggested"]["levels"]["status_resistance"] == 5


def test_unlocked_stats_worth_nothing_are_freed():
    wasted = dict(hp=10, mp=10, exp=10, normal_damage=10, status_resistance=10, magic_attack=10)
    result = run(legion(60, **wasted))
    assert not set(suggested(result)[1]) & set(wasted)


def efficiencies_after(result):
    """The efficiencies MapleScouter gives once the suggestion is in place: each pool grew by what it gained."""
    side, table = result["suggested"], hyper.stats()
    worn = {key: hyper.value(table[key], level) for key, level in side["levels"].items()}
    held = {key: LEGION[key]["per_point"] * level for key, level in side["legion"]["levels"].items()}
    stats = {"mainStatAbseff1": "luk", "subStatAbseff1": "dex", "ssubStatAbseff1": "str"}
    percent = {eff: eff.replace("Abseff1", "eff1") for eff in stats}  # Legion stats are multiplied by stat %
    grown = 1 + sum(EFF[eff] * worn[key] + EFF[percent[eff]] * held[key] for eff, key in stats.items())
    gained = {
        "dmgeff1": worn["damage"] + worn["boss_damage"] + held["boss_damage"],
        "atkeff1": worn["attack"] + held["attack"],
        "cridmgeff1": worn["crit_damage"] + held["crit_damage"],
    }
    new = {eff: EFF[eff] / grown for eff in (*stats, *percent.values())}
    new.update({eff: EFF[eff] / (1 + EFF[eff] * gain) for eff, gain in gained.items()})
    for eff in ("igreff1", "igreff1_380"):
        left = EFF[eff] / (0.01 + EFF[eff]) * (1 - worn["ied"] / 100) * (1 - held["ied"] / 100)
        new[eff] = 0.01 * left / (1 - left)
    return calculated(**new)


def test_running_on_the_joint_suggestion_reports_already_optimized():
    first = run(legion(150), crit=95)
    side = first["suggested"]
    again = run(
        legion(150, **side["legion"]["levels"]),
        calc=efficiencies_after(first),
        crit=95 + crit_of(side),
        user=scan(buffDuration=40),
        **side["levels"],
    )
    assert again["already_optimized"] and again["suggested"] == again["current"] == side
    assert again["fd_percent"] == {"300": 0, "380": 0}


def test_crit_is_split_between_the_sources():
    # 75% without either source: more than hyper's 25% could be bought for, so Legion takes a share.
    result = run(legion(100), crit=75)
    found, held = suggested(result)
    assert found["crit_rate"] and held["crit_rate"]
    assert crit_of(result["suggested"]) == 25
    # One side fixed: the other makes up the rest.
    kept = run(legion(100), keep=["crit_rate"], crit=95, crit_rate=5)
    assert suggested(kept)[0]["crit_rate"] == 5 and suggested(kept)[1]["crit_rate"] == 5
    locked = run(legion(100, lock=["crit_rate"], crit_rate=6), crit=100)
    assert suggested(locked)[1]["crit_rate"] == 6 and "crit_rate" not in suggested(locked)[0]


def test_no_crit_is_redundant_at_any_crit_or_budget():
    crit_levels = hyper.stats()["crit_rate"]
    for crit, points, level in itertools.product((62, 71, 80, 88.5, 93, 99, 100, 112), (5, 60, 170), (200, 280)):
        result = run(legion(points), user=scan(level), crit=crit)
        side = result["suggested"]
        picked, held = side["levels"]["crit_rate"], side["legion"]["levels"]["crit_rate"]
        total = crit + crit_of(side)
        if crit >= 100:
            assert picked == held == 0
        elif total < 100:
            assert "only gets to" in result["warnings"][0]
        if picked:
            assert crit + hyper.value(crit_levels, picked - 1) + held < 100
        if held:
            assert total - 1 < 100


def test_a_tiny_budget_goes_into_crit_first_and_the_warning_says_how_far_it_gets():
    result = run(legion(3), user=scan(143), crit=60)  # 12 hyper points: level 3 costs 7, level 4 costs 15
    assert result["blockers"] == []
    found, held = suggested(result)
    assert found["crit_rate"] == 3 and held == {"crit_rate": 3}
    # What can't reach the next Critical Rate level is still spent by value.
    assert result["suggested"]["cost"] > 7
    assert "Critical Rate only gets to 66%" in result["warnings"][0] and "most" in result["warnings"][0]
    assert not result["already_optimized"]


def test_locks_that_stop_crit_reaching_100_say_so_and_crit_is_still_maximised():
    result = run(legion(80, lock=["crit_rate"], crit_rate=2), crit=62)
    found, held = suggested(result)
    assert found["crit_rate"] == 15 and held["crit_rate"] == 2
    assert "only gets to 87%" in result["warnings"][0] and "kept and locked" in result["warnings"][0]
    # Locking other stats can take the points crit needs.
    crowded = run(legion(40, lock=["exp"], exp=35), keep=["crit_rate"], crit=80)
    assert suggested(crowded)[1] == {"exp": 35, "crit_rate": 5}
    assert "only gets to 85%" in crowded["warnings"][0] and "kept and locked" in crowded["warnings"][0]


def test_a_legion_crit_surplus_moves_to_other_stats():
    result = run(legion(40, crit_rate=40), crit=120, keep=["crit_rate"])
    held = suggested(result)[1]
    assert held["crit_rate"] == 20 and sum(held.values()) == 40
    assert result["fd_percent"]["380"] > 0


def test_raising_crit_to_100_is_suggested_without_an_fd_gain():
    held = dict(crit_damage=10)
    result = run(legion(10, **held), keep=KEEP_ALL, crit=95)
    assert suggested(result)[1] == {"crit_damage": 5, "crit_rate": 5}
    assert not result["already_optimized"] and result["fd_percent"]["380"] < 0


def test_spare_crit_with_nothing_to_buy_is_already_optimized():
    free = ("crit_rate", "exp")
    result = run(legion(20, lock=all_but(*free), crit_rate=20), keep=KEEP_ALL, crit=110)
    assert result["already_optimized"] and result["suggested"] == result["current"]
    assert "10 Legion points in Critical Rate would still keep you at 100%" in result["warnings"][0]


def test_archer_crit_over_100_is_worth_vicious_shot_crit_damage():
    co = hyper.coefficients(MERCEDES, CASE["calculated"], True)
    base = hyper.merged(levels(), board(crit_rate=10))
    more = hyper.merged(levels(), board(crit_rate=20))
    assert hyper.fd_percent(co, base, more, "380") == pytest.approx(0.294 * 10 * EFF["cridmgeff1"] * 100)
    assert hyper.fd_percent(co, more, base, "380") < 0
    # Not for other classes, and not with Legion off.
    for plain in (hyper.coefficients(SHADOWER, CASE["calculated"], True), hyper.coefficients(MERCEDES, CASE["calculated"])):
        assert hyper.fd_percent(plain, base, more, "380") == 0


def test_an_archer_buys_crit_over_100_when_it_beats_the_alternatives():
    # Boss Damage and IED are locked away: after Critical Damage, crit is the best thing left.
    board_ = legion(70, lock=["boss_damage", "ied"])
    held = suggested(run(board_, info=MERCEDES, keep=KEEP_ALL))[1]
    assert held["crit_damage"] == 40 and held["crit_rate"] == 30
    assert "crit_rate" not in suggested(run(board_, keep=KEEP_ALL))[1]


def test_an_archer_under_100_reaches_the_floor_before_buying_crit_damage():
    found, held = suggested(run(legion(12), info=MERCEDES, keep=KEEP_ALL, crit=92))
    assert held == {"crit_rate": 8, "crit_damage": 4}
    assert suggested(run(legion(6), info=MERCEDES, keep=KEEP_ALL, crit=92))[1] == {"crit_rate": 6}


def test_an_archers_spare_crit_isnt_called_free():
    result = run(legion(40, lock=all_but("crit_rate"), crit_rate=40), info=MERCEDES, keep=KEEP_ALL, crit=140)
    assert result["already_optimized"] and result["warnings"] == []


def test_int_classes_use_magic_att_and_the_rest_attack_power():
    for info, used, unused in ((BISHOP, "magic_attack", "attack"), (SHADOWER, "attack", "magic_attack")):
        held = suggested(run(legion(200), info=info))[1]
        assert held[used] == 15 and unused not in held
    current, new = levels(), hyper.merged(levels(), board(attack=5, magic_attack=10))
    assert hyper.apply(BISHOP, scan(), current, new)["stat"]["atkBase"] == "3010"
    assert hyper.apply(SHADOWER, scan(), current, new)["stat"]["atkBase"] == "3005"


@pytest.mark.parametrize("main", [1, 0.15])
def test_a_tight_budget_fills_main_stat_then_buff_duration_then_secondary(main):
    # At 0.15 of the fixture's main stat efficiency, LUK is worth less per point than Buff Duration measured.
    eff = EFF["mainStateff1"] * main
    calc = calculated(mainStateff1=eff)
    free = ("luk", "dex", "str", "buff_duration")

    def spend(points):
        return suggested(run(legion(points, lock=all_but(*free)), calc=calc, keep=KEEP_ALL))[1]

    assert spend(15) == {"luk": 15}
    assert spend(30) == {"luk": 15, "buff_duration": 15}
    assert spend(55) == {"luk": 15, "buff_duration": 40}
    last = spend(60)
    assert last.pop("luk") == 15 and last.pop("buff_duration") == 40 and sum(last.values()) == 5


def test_buff_duration_stays_between_the_classs_main_and_secondary_stat():
    value = hyper.coefficients(SHADOWER, CASE["calculated"], True)["buff_duration"]
    assert value == hyper.BUFF_DURATION_FD == 0.000077
    assert 5 * EFF["subStateff1"] < value < 5 * EFF["mainStateff1"]
    # A secondary stat worth more than the measured value pushes it up, but never past the main stat.
    raised = hyper.coefficients(SHADOWER, calculated(subStateff1=1.6e-5), True)["buff_duration"]
    assert 5 * 1.6e-5 < raised < 5 * EFF["mainStateff1"]
    # Xenon's three stats are all main stats, so none of them pushes it up.
    even = calculated(mainStateff1=5e-5, subStateff1=5e-5, ssubStateff1=5e-5)
    assert hyper.coefficients(XENON, even, True)["buff_duration"] == hyper.BUFF_DURATION_FD


def test_legion_stats_are_multiplied_by_stat_percent_and_hyper_stats_are_not():
    co = hyper.coefficients(SHADOWER, CASE["calculated"], True)
    for key, eff in (("luk", "mainStateff1"), ("dex", "subStateff1"), ("str", "ssubStateff1")):
        after = hyper.merged(levels(), board(**{key: 15}))
        assert hyper.fd_percent(co, levels(), after, "380") == pytest.approx(75 * EFF[eff] * 100)
    assert hyper.fd_percent(co, levels(), levels(luk=1), "380") == pytest.approx(30 * EFF["mainStatAbseff1"] * 100)


def with_defense_term(term):
    """A calculation whose IED defense term is `term` (a +1% IED line is worth 0.01(1 - term) / term)."""
    eff = 0.01 * (1 - term) / term
    return calculated(igreff1=eff, igreff1_380=eff)


def test_a_low_ied_character_fills_ied_first_and_a_high_ied_one_does_not():
    low = suggested(run(legion(25), calc=with_defense_term(0.3), user=scan(ignoreDef=40), keep=KEEP_ALL))[1]
    assert low == {"ied": 25}
    high = suggested(run(legion(25), calc=with_defense_term(0.97), user=scan(ignoreDef=98), keep=KEEP_ALL))[1]
    assert "ied" not in high


def test_legion_ied_is_valued_against_its_own_current_points():
    co = hyper.coefficients(SHADOWER, with_defense_term(0.6), True)

    def gain(before, after, term=co):
        return hyper.fd_percent(
            term, hyper.merged(levels(), board(ied=before)), hyper.merged(levels(), board(ied=after)), "380"
        )

    # The same scanned total with 20 points already in it leaves less defense outside Legion to share.
    assert gain(20, 21) == pytest.approx(gain(0, 1) / (1 - 0.20))
    # Up 40 and back from where that leaves the defense term is no change at all.
    up = 1 + gain(0, 40) / 100
    raised = hyper.coefficients(SHADOWER, with_defense_term(0.6 * up), True)
    assert (up * (1 + gain(40, 0, raised) / 100) - 1) * 100 == pytest.approx(0, abs=1e-9)


def test_a_board_over_its_points_is_blocked():
    result = run(legion(50, boss_damage=40, ied=20))
    assert "uses 60 points; you entered 50" in result["blockers"][0] and "suggested" not in result


@pytest.mark.parametrize(
    ("hyper_levels", "held", "stat", "crit", "message"),
    [
        (dict(boss_damage=15), dict(boss_damage=20), dict(bossDmg=70), 100, "Hyper + Legion Boss Damage (+75)"),
        ({}, dict(buff_duration=40), dict(buffDuration=20), 100, "Legion Buff Duration (+40)"),
        # 45% and 40% together ignore 67% of defense, not 85%.
        (dict(ied=15), dict(ied=40), dict(ignoreDef=66), 100, "Hyper + Legion Ignore Defense (+67)"),
        (dict(crit_rate=15), dict(crit_rate=40), dict(critical=100), 60, "Critical Rate (+65%) is more than your in-combat"),
    ],
)
def test_stats_the_scan_cannot_hold_are_blocked(hyper_levels, held, stat, crit, message):
    result = run(legion(100, **held), user=scan(**stat), crit=crit, **hyper_levels)
    assert any(message in b for b in result["blockers"])
    assert result["blockers"][-1] == "Enter the levels of the hyper stat preset and the Legion board you scanned with."


def test_apply_puts_both_sources_in_the_scouter_input():
    current = hyper.merged(levels(ied=10, boss_damage=5, crit_rate=5), board(ied=20, buff_duration=10, crit_rate=10))
    after = hyper.merged(
        levels(ied=12, boss_damage=10, crit_rate=0),
        board(ied=40, boss_damage=30, luk=15, normal_damage=3, crit_rate=12, hp=15),
    )
    stat = hyper.apply(SHADOWER, scan(buffDuration=25), current, after)["stat"]
    # 95% total with hyper 30% and Legion 20%: each is taken out, then 36% and 40% go in.
    assert float(stat["ignoreDef"]) == pytest.approx(100 - 5 / 0.7 / 0.8 * 0.64 * 0.6)
    assert stat["bossDmg"] == str(300 - 15 + 35 + 30) and stat["mainStatBase"] == str(6000 + 75)
    assert stat["mainStatAbs"] == "20000"
    assert stat["buffDuration"] == "15" and stat["normalDmg"] == "40"
    assert stat["critical"] == "100"  # 97 after the swap, held at MapleScouter's 100% minimum
    assert stat["atkBase"] == "3000"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ([1], "as an object"),
        ({"x": 1}, "as an object"),
        ({"enabled": 1}, "on or off"),
        ({"restore_keep": 1}, "restore_keep"),
        ({"points": 0}, "Legion points must be a whole number from 1 to 440"),
        ({"points": 441}, "from 1 to 440"),
        ({"points": True}, "Legion points"),
        ({"points": 10.5}, "Legion points"),
        ({"levels": {"luk": 16}}, "Legion LUK must be a whole number from 0 to 15"),
        ({"levels": {"ied": True}}, "Legion Ignore Defense"),
        ({"levels": {"ied": 1.5}}, "Legion Ignore Defense"),
        ({"levels": {"damage": 1}}, "Unsupported Legion stat"),
        ({"lock": ["damage"]}, "Unsupported Legion stat in Lock"),
        ({"lock": [["ied"]]}, "Unsupported Legion stat in Lock"),
    ],
)
def test_invalid_legion_settings_are_rejected(change, message):
    settings = change if isinstance(change, list) else {**legion(10), **change}
    with pytest.raises(ValueError, match=message):
        hyper.clean({"levels": {}, "keep": ["crit_rate"], "crit_rate": 100, "legion": settings})


def test_legion_settings_saved_before_they_existed_are_off():
    cleaned = hyper.clean({"levels": {}, "keep": ["crit_rate"]})
    assert cleaned["legion"] == {"enabled": False, "points": 0, "levels": board(), "lock": set(), "restore_keep": False}


def test_the_in_combat_crit_is_needed_unless_every_source_stays():
    request = {"levels": {}, "keep": ["crit_rate"], "legion": legion(10)}
    with pytest.raises(ValueError, match="in-combat Critical Rate"):
        hyper.clean(request)
    assert hyper.clean({**request, "legion": legion(10, lock=["crit_rate"])})["crit_rate"] is None
