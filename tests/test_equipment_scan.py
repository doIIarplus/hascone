import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from test_app import ID, client

from equipment_save import save
from equipment_scan import capabilities, grid, hover, hovered_slot, icons, tooltip_bounds
from flaming import characters
from flaming.stats import ReadError
from scouter import profiles

FIXTURES = Path(__file__).parent / 'fixtures/equipment_hover'
ZERO = Path(__file__).parent / 'fixtures/zero'


def frame(slot):
    return cv2.imread(str(FIXTURES/(slot+'.png')))


def replay(crops, **kwargs):
    records=json.loads((FIXTURES/'readings.json').read_text(encoding='utf8'))
    return [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]


def zero_hover(name, slot):
    records=json.loads((ZERO/'readings.json').read_text(encoding='utf8'))
    def reader(crops, **kwargs):
        return [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]
    return hover(cv2.imread(str(ZERO/(name+'.png'))),reader,slot)


def test_live_grid_and_wrong_slot():
    image=frame('grid')
    result=grid(image)
    assert len(result['slots']) == 25
    assert hovered_slot(image,(1175,240)) == 'hat'
    assert hovered_slot(image,(998,284)) == 'eye'
    with pytest.raises(ReadError):
        hovered_slot(image,(600,200))
    image[250:450,1000:1270]=0
    with pytest.raises(ReadError):
        grid(image)


def test_filtered_tooltip_footer_requires_continuous_edge_and_corner(monkeypatch):
    import equipment_scan

    x, ay, bottom = 20, 120, 400
    image = np.full((500, 400, 3), 50, dtype=np.uint8)
    image[bottom - 2, x + 20:x + 300] = 64
    image[bottom - 1, x + 20:x + 300] = 20
    image[bottom - 11:bottom, x + 306:x + 323] = equipment_scan.template("tooltip_bottom_right")
    monkeypatch.setattr(equipment_scan, "_find_currently_equipped", lambda *args: (1, x + 155, ay))
    assert tooltip_bounds(image) == (x, ay, bottom)
    # A horizontal line without the tooltip's corner is insufficient.
    image[bottom - 11:bottom, x + 306:x + 323] = 50
    with pytest.raises(ReadError, match="bottom edge"):
        tooltip_bounds(image)


def test_hat_combines_stars_flames_and_potential():
    result=hover(frame('hat'),replay,'hat')
    assert result['required_level']==150
    assert result['starforce']['stars']==22
    assert {s['name']:s['value'] for s in result['stats']} == {'STR':64,'DEX':24,'All Stats':6,'Max MP':2700}
    assert result['potential']['line_tiers']==['Legendary','Unique','Unique']


def test_weapon_does_not_include_soul_or_starforce_in_flames():
    result=hover(frame('weapon'),replay,'weapon')
    assert result['weapon_attack']=={'ATT':778,'MATT':124}
    assert next(s['value'] for s in result['stats'] if s['name']=='Attack Power')==210
    assert result['potential']['lines']==['Boss Damage +35%','Boss Damage +40%','Attack Power +10%']


def test_glove_prime_lines():
    result=hover(frame('gloves'),replay,'gloves')
    assert result['starforce']['stars']==18
    assert result['potential']['line_tiers'].count(result['potential']['rank'])==2
    assert result['potential']['lines'][:2]==['Critical Damage +8%']*2


def test_kanna_talisman_reads_26_star_layout():
    from starforce.vision import read

    # A secondary whose read fails is silently recorded as having no stars.
    result=read(frame('talisman'))
    assert (result['stars'],result['max_stars'])==(21,26)


def test_zero_grid_and_mirrored_swords():
    # Zero's window adds a Job Weapon tab and a locked Astra cell; the grid is unchanged.
    assert len(grid(cv2.imread(str(ZERO/'grid.png')))['slots'])==19
    lazuli,lapis=zero_hover('lazuli','weapon'),zero_hover('lapis','secondary')
    assert (lazuli['item'],lapis['item'])==('Lazuli Type 9','Lapis Type 9')
    assert lazuli['starforce']['stars']==lapis['starforce']['stars']==16
    assert lazuli['potential']['lines']==lapis['potential']['lines']
    assert lazuli['weapon_attack']=={'ATT':415}


@pytest.mark.parametrize('slot',['ring_4','badge','medal'])
def test_live_non_enhanceable_items(slot):
    result=hover(frame(slot),replay,slot)
    assert result['flameable'] is False
    assert result['cubeable'] is False
    assert result['starforce']['status']=='not_applicable'
    assert 'stats' not in result
    if slot=='ring_4':
        assert result['ring_level']==4


def test_item_specific_exceptions():
    assert capabilities('medal','Immortal Legacy',None,[],'')['flameable'] is True
    assert capabilities('medal','Maple Campus',None,[],'')['flameable'] is False
    for name in ('Ghost Ship Exorcist','Sengoku Hakase Badge'):
        assert capabilities('badge',name,None,[],'')['cubeable'] is True
    assert capabilities('badge','Crystal Ventus Badge',None,[],'')['cubeable'] is False


def test_clipped_tooltip_rejected():
    image=frame('hat')
    x,y,b=tooltip_bounds(image)
    image[b-10:b+2,x:x+325]=0
    with pytest.raises(ReadError):
        tooltip_bounds(image)


def test_save_equipment_then_hover_and_ring(client):
    profile=characters.load(ID)
    result=grid(frame('grid'))
    save(profile,result,icons(frame('grid'),result))
    assert len(characters.load(ID)['equipment'])==25
    result=hover(frame('hat'),replay,'hat')
    save(characters.load(ID),result,icons(frame('hat'),result))
    assert characters.load(ID)['equipment']['hat']['starforce']['stars']==22
    result=hover(frame('ring_4'),replay,'ring_4')
    save(characters.load(ID),result,icons(frame('ring_4'),result))
    assert profiles.load(ID)['inputs']['special.continuosRing']=='4'


def test_persistent_camera_reused(monkeypatch):
    import capture
    import utils.wgc_camera as wgc
    camera=Mock()
    camera.grab_fresh.return_value=np.zeros((1080,1920,3),np.uint8)
    constructor=Mock(return_value=camera)
    monkeypatch.setattr(wgc,'WgcCamera',constructor)
    monkeypatch.setattr(capture,'windows',lambda:[{'id':1}])
    monkeypatch.setattr(capture,'_camera',None)
    monkeypatch.setattr(capture,'_camera_hwnd',None)
    capture.frame(1)
    capture.frame(1)
    constructor.assert_called_once()
    camera.release.assert_not_called()


def test_stat_source_cell_rejects_previous_tooltip(monkeypatch):
    from scouter import vision
    monkeypatch.setattr(vision,'origin',lambda _: (844,162))
    vision.verify_hover(None,(1060,510),'STR')
    with pytest.raises(ReadError):
        vision.verify_hover(None,(1060,510),'ATT')
    vision.verify_hover(None,(1060,637),'ATT')


@pytest.mark.parametrize("heading,confidence,cleared", [("[Base Value]", .99, True), ("", 0, False), ("Base Value", .5, False)])
def test_absent_attack_row_only_clears_with_visible_next_section(monkeypatch, heading, confidence, cleared):
    from scouter import vision
    monkeypatch.setattr(vision, "anchor", lambda *a, **k: (10, 10))
    reader = Mock(side_effect=[[("Base Value : 3185", .99), ("% Value : 51 %", .99), ("", 0)], [(heading, confidence)]])
    result = vision.tooltip(np.zeros((200, 300, 3), dtype=np.uint8), reader)
    assert (result["values"].get("unaffected", {}).get("value") == "0") is cleared


def test_scouter_critical_rate_error_is_actionable():
    from scouter.client import validate_score
    with pytest.raises(ValueError, match="100% critical rate"):
        validate_score({"boss380_hexaStat": -6})
    validate_score({"boss380_hexaStat": 47411, "specEfficiency": {}, "hexaUsed": [0, 0]})


@pytest.mark.parametrize("stat,y,left,right,wrong", [
    ("STR",346,12,239,"DEX"), ("DEX",346,240,449,"STR"),
    ("INT",368,12,239,"LUK"), ("LUK",368,240,449,"INT"),
    ("HP",324,12,239,"STR"), ("ATT",473,12,239,"MATT"),
    ("MATT",495,12,239,"ATT"),
])
def test_hover_accepts_whole_row_but_rejects_other_stats(monkeypatch,stat,y,left,right,wrong):
    from scouter import vision
    monkeypatch.setattr(vision,"origin",lambda _: (400,100))
    for x in (left,left+20,(left+right)//2,right):
        for dy in (-10,0,11):
            point=(400+x,100+y+dy)
            vision.verify_hover(None,point,stat)
            with pytest.raises(ReadError):
                vision.verify_hover(None,point,wrong)
    for point in ((400+left-1,100+y),(400+right+1,100+y),(400+left,100+y-11),(400+left,100+y+12),None):
        with pytest.raises(ReadError):
            vision.verify_hover(None,point,stat)


def test_low_confidence_name_retries_alone():
    calls=[]
    def reader(crops, **kwargs):
        results=replay(crops)
        calls.append((len(crops), kwargs))
        if len(calls)==1:
            results[0]=[results[0][0], .7]
        return results
    result=hover(frame('hat'), reader, 'hat')
    assert result['item']=='Royal Warrior Helm'
    assert calls[1]==(1, {'use_cache': False})


def test_expanded_bonus_details_recover_cursor_obscured_int():
    records = json.loads((FIXTURES/'dreamy_belt_readings.json').read_text(encoding='utf-8'))
    def reader(crops, **kwargs):
        return [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]
    result = hover(frame('dreamy_belt'), reader, 'belt')
    assert {s['name']:s['value'] for s in result['stats']} == {
        'INT':102, 'LUK':36, 'All Stats':6, 'Reduced level requirement':-25}
    assert result['required_level'] == 200
    assert len(result['potential']['lines']) == 3


def test_level_reduction_flame_is_not_a_covered_stat():
    import equipment_scan
    records = json.loads((FIXTURES/'dreamy_belt_readings.json').read_text(encoding='utf-8'))
    def reader(crops, **kwargs):
        return [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]
    image = frame('dreamy_belt')
    x, ay, bottom = tooltip_bounds(image, allow_clipped_footer=True)
    rows = equipment_scan.row_regions(image, x, ay + 53, bottom - 12)
    crops = [equipment_scan.mono(image[ay-70:ay-48, x+15:x+310])] + [equipment_scan.row_crop(image, x, r) for r in rows]
    result = {'errors': []}
    # Without the dropped block the cursor made, only the cyan "(200 - 25)" on the
    # Required Level row is left to trip the covered-stat check.
    *_, covered = equipment_scan._scan_stat_rows(image, x, reader, rows, reader(crops), result)
    assert result['required_level'] == 200 and not covered


def test_long_stat_row_survives_a_misread_padded_retry():
    """Issue 32: "Max HP +3405 (150 +255 +3000)" reads at 0.968 and its padded retry as
    "+3405 (150+255+000"; the doubled retry confirms it and the flame is saved."""
    records = json.loads((FIXTURES/'dreamy_belt_hp_flame_readings.json').read_text(encoding='utf-8'))
    calls = []
    def reader(crops, **kwargs):
        calls.extend((c.shape, kwargs) for c in crops)
        return [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]
    result = hover(frame('dreamy_belt_hp_flame'), reader, 'belt')
    assert result['item'] == 'Dreamy Belt' and result['required_level'] == 200
    assert {s['name']: s['value'] for s in result['stats']} == {'STR': 36, 'LUK': 102, 'All Stats': 5, 'Max HP': 3000}
    assert ((42, 606, 3), {'use_cache': False}) in calls


@pytest.mark.parametrize("text,expected", [
    ("Max HP +3405 (150 +255 +3000)", ("maxhp", 3405, False, (150, 255, 3000))),
    ("MaxHP+3405 (150+255+3000)", ("maxhp", 3405, False, (150, 255, 3000))),
    ("All Stats +5% (0% +5%)", ("allstats", 5, True, (0, 5))),
    ("All Stat +5% (0% +5%)", ("allstats", 5, True, (0, 5))),
    ("MaxMP +150", ("maxmp", 150, False, ())),
    ("LUK : +13%", ("luk", 13, True, ())),
    ("STR +195 (50 +145", ("str", 195, False, (50, 145))),            # closing ")" dropped
    ("LUK:282 (50 +130 +102)", ("luk", 282, False, (50, 130, 102))),  # total's "+" dropped
    ("All Stats +6% (0 +6%)", ("allstats", 6, True, (0, 6))),          # base without "%"
])
def test_stat_row_reads_label_total_and_breakdown(text, expected):
    from equipment_scan import stat_row
    assert stat_row(text) == expected


@pytest.mark.parametrize("text", [
    "MaxHP +3405 (150+255+000",    # unclosed and does not add up
    "MaxHP +3405 (150+255+000)",   # parts do not add up
    "STR +195 (50% +145)",         # percent part on a flat row
    "STR +195 (50+145) x",         # trailing text
    "Required Level Lv. 200",
])
def test_stat_row_rejects_unreadable_rows(text):
    from equipment_scan import stat_row
    with pytest.raises(ReadError):
        stat_row(text)


@pytest.mark.parametrize("retries,accepted", [
    ([("MaxHP +3405 (150+255+000", .92), ("Max HP +3405 (150 +255 +3000)", .99)], True),
    ([("Max HP +3405 (150 +255 +3000)", .93)], True),
    # A retry with a different total that adds up is a real disagreement, never outvoted.
    ([("Max HP +3406 (150 +256 +3000)", .99), ("Max HP +3405 (150 +255 +3000)", .99)], False),
    ([("MaxHP +3405 (150+255+000", .92), ("MaxHP +3405 (150+255+000)", .99)], False),
])
def test_stat_row_retry_compares_meaning(retries, accepted):
    from equipment_scan import _scan_stat_rows
    image = np.zeros((40, 330, 3), dtype=np.uint8)
    reader = Mock(side_effect=[[r] for r in retries])
    args = (image, 0, reader, [(0, 20)], [("Belt", 1), ("Max HP +3405 (150 +255 +3000)", .968)], {})
    if accepted:
        assert _scan_stat_rows(*args)[2] == 1
    else:
        with pytest.raises(ReadError, match="Stat row is unclear"):
            _scan_stat_rows(*args)


def test_confident_stat_row_is_never_stricter_than_text_check(monkeypatch):
    """A confident reading stat_row rejects (parts not adding up) is accepted as before,
    without building or reading any retry crop."""
    import equipment_scan
    monkeypatch.setattr(equipment_scan, "stat_row_variants", Mock(side_effect=AssertionError("built")))
    reader = Mock(side_effect=AssertionError("read"))
    image = np.zeros((40, 330, 3), dtype=np.uint8)
    rows = [("Belt", 1), ("Attack Power +350 (200 +100)", .98)]
    assert equipment_scan._scan_stat_rows(image, 0, reader, [(0, 20)], rows, {})[2] == 1


@pytest.mark.parametrize("retry,accepted", [
    ("Attack Power +350 (200 +100)", True),
    ("Attack Power +350 (200 +120)", False),  # a different reading, also not adding up
])
def test_uncertain_unsummed_stat_row_falls_back_to_text_check(retry, accepted):
    """An uncertain row whose parts don't add up is confirmed the old way: by a matching retry."""
    from equipment_scan import _scan_stat_rows
    image = np.zeros((40, 330, 3), dtype=np.uint8)
    # Two stat-row retries (neither parses), then the plain text check's padded retry.
    reader = Mock(side_effect=[[(retry, .95)]] * 3)
    args = (image, 0, reader, [(0, 20)], [("Belt", 1), ("Attack Power +350 (200 +100)", .95)], {})
    if accepted:
        assert _scan_stat_rows(*args)[2] == 1
    else:
        with pytest.raises(ReadError, match="Stat row is unclear"):
            _scan_stat_rows(*args)
    assert reader.call_count == 3


def covered_reader(fallback):
    """Replay known crops; a crop the cursor changed reads as FALLBACK, as OCR would."""
    records = json.loads((FIXTURES/'readings.json').read_text(encoding='utf8'))
    def reader(crops, **kwargs):
        return [records.get(str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest(), (fallback, .99)) for c in crops]
    return reader


def test_cursor_over_a_stat_label_fails_instead_of_dropping_the_flame():
    # The hat's "All Stats +6% (0% +6%)" row; the cursor's glove hides "All".
    image = frame('hat')
    x = tooltip_bounds(image)[0]
    assert {s['name'] for s in hover(image, replay, 'hat')['stats']} >= {'All Stats'}
    image[516:529, x + 15 : x + 40] = 255
    with pytest.raises(ReadError, match='cursor is covering a stat'):
        hover(image, covered_reader('Stats +6% (0% +6%)'), 'hat')


def test_cursor_joining_stat_lines_fails_instead_of_dropping_them():
    # A bright cursor edge spanning DEX and All Stats merges them into one tall block.
    image = frame('hat')
    x = tooltip_bounds(image)[0]
    image[505:525, x + 16 : x + 20] = 255
    with pytest.raises(ReadError, match='cursor is covering a stat'):
        hover(image, covered_reader('unused'), 'hat')


def test_invalid_bonus_detail_is_not_silently_dropped():
    from equipment_scan import parse_bonus_detail
    with pytest.raises(ReadError):
        parse_bonus_detail('INT LUK +3?')


def test_stat_label_read_without_its_space_is_still_a_stat():
    # OCR can read "Max MP" as "MaxMP"; that must not look like a covered line.
    records = json.loads((FIXTURES/'readings.json').read_text(encoding='utf8'))
    def reader(crops, **kwargs):
        out = [records[str(c.shape)+hashlib.sha256(c.tobytes()).hexdigest()] for c in crops]
        return [(text.replace('Max MP', 'MaxMP'), quality) for text, quality in out]
    stats = {s['name']: s['value'] for s in hover(frame('hat'), reader, 'hat')['stats']}
    assert stats['Max MP'] == 2700
