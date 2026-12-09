"""Equipment grid and item tooltip readers."""

import hashlib
import re
from dataclasses import asdict
from functools import lru_cache

import cv2
import numpy as np

from flaming.stats import ReadError, parse_stat
from ocr_confidence import AUTO_CONFIDENCE, padded, verify
from utils.payload_data import read_payload_bytes, read_payload_json


@lru_cache(maxsize=12)
def template(name):
    return cv2.imdecode(
        np.frombuffer(read_payload_bytes("images/window/equipment/" + name + ".png"), np.uint8), cv2.IMREAD_COLOR
    )


def panel_origin(frame):
    ref = template("windows_title")
    scores = cv2.matchTemplate(frame, ref, cv2.TM_CCOEFF_NORMED)
    _, quality, _, (x, y) = cv2.minMaxLoc(scores)
    if quality < 0.97:
        raise ReadError("Open Equipment and leave its title bar visible.")
    return x - 11, y - 7


def grid(frame):
    x, y = panel_origin(frame)
    layout = read_payload_json("src/flaming_data/equipment_layout.json")
    if x < 0 or y < 0 or x + 366 > frame.shape[1] or y + 443 > frame.shape[0]:
        raise ReadError("Move the whole Equipment window on screen.")
    slots = {}
    for slot, box in layout["slots"].items():
        sx, sy = x + 27 + box["x"], y + 99 + box["y"]
        gap = frame[sy + 6 : sy + 36, sx - 3 : sx - 1]
        # Filtering blends the white gap with the adjacent slot outline.
        if np.mean(gap.min(axis=2) > 200) < 0.9:
            raise ReadError("Move the cursor and overlapping windows away from the equipment grid.")
        icon = frame[sy + 4 : sy + 38, sx + 4 : sx + 38]
        center = icon[4:-4, 4:-4]
        if center.std() < 20 and (center.min(axis=2) < 90).sum() < 10:
            continue
        if center.std() <= 35 or (center.min(axis=2) < 90).sum() < 15:
            raise ReadError("Cannot distinguish the item in " + slot + "; uncover the grid.")
        slots[slot] = {"icon_hash": hashlib.sha256(icon.tobytes()).hexdigest(), "icon_box": [sx + 4, sy + 4, 34, 34]}
    if not slots:
        raise ReadError("No equipped items detected. Switch to the Equipment tab.")
    return {"kind": "equipment", "slots": slots, "bounds": [x, y, 366, 443]}


def hovered_slot(frame, point, origin=None):
    x, y = origin or panel_origin(frame)
    if point is None:
        return None
    layout = read_payload_json("src/flaming_data/equipment_layout.json")
    for slot, box in layout["slots"].items():
        sx, sy = x + 27 + box["x"], y + 99 + box["y"]
        if sx <= point[0] < sx + 42 and sy <= point[1] < sy + 42:
            return slot
    raise ReadError("Hover an item in the Equipment grid, not an inventory or comparison item.")


def _glyph_mask(image):
    # Transparent panel backgrounds vary. Match the actual glyphs only.
    return (image.min(axis=2) > 140).astype(np.uint8) * 255


def _verified_bottom_candidates(frame, x, ay, coverage, *, coverage_min=0.8, corner_min=0.9):
    """A bright animated background can hide part of the translucent edge. Require both
    a mostly continuous bottom line and its rounded corner; lowering the line threshold
    alone can accept the game's HUD instead."""
    corner = cv2.cvtColor(template("tooltip_bottom_right"), cv2.COLOR_BGR2GRAY)
    verified = []
    for offset in np.flatnonzero(coverage > coverage_min):
        bottom = ay + 65 + int(offset) + 3
        crop = frame[bottom - 11 : bottom, x + 306 : x + 323]
        if crop.shape[:2] == corner.shape:
            quality = cv2.matchTemplate(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), corner, cv2.TM_CCOEFF_NORMED)[0, 0]
            if quality >= corner_min:
                verified.append(offset)
    return np.array(verified)


def _find_currently_equipped(frame, near=None):
    """Locate the tooltip's "Currently Equipped" label, optionally only near a known spot."""
    ref = _glyph_mask(template("currently_equipped"))
    ox = oy = 0
    area = frame
    if near is not None:
        ox, oy = max(0, near[0] - 40), max(0, near[1] - 40)
        area = frame[oy : near[1] + ref.shape[0] + 40, ox : near[0] + ref.shape[1] + 40]
        if area.shape[0] < ref.shape[0] or area.shape[1] < ref.shape[1]:
            return 0.0, 0, 0
    scores = cv2.matchTemplate(_glyph_mask(area), ref, cv2.TM_CCOEFF_NORMED)
    _, q, _, (ax, ay) = cv2.minMaxLoc(scores)
    return q, ax + ox, ay + oy


# Reader frames whose last row is the bottom of the game screen: 1366 x 768
# (native, or a stretched Default Ratio UI) and 1920 x 1080 Ideal Ratio. The
# half-size 2560 x 1440 path pads its 720-row UI, so its frame bottom is not the screen's.
SCREEN_BOTTOM_FRAMES = ((768, 1366), (1080, 1920))


def tooltip_bounds(frame, allow_clipped_footer=False, near=None):
    q, ax, ay = _find_currently_equipped(frame, near)
    if q < 0.95:
        raise ReadError("Hover an equipped item until its Currently Equipped tooltip appears.")
    x = ax - 155
    if x < 0 or x + 323 > frame.shape[1] or ay < 105:
        raise ReadError("Keep the item name, stars and full tooltip width on screen.")
    return x, ay, tooltip_bottom(frame, x, ay, allow_clipped_footer)


def tooltip_bottom(frame, x, ay, allow_clipped_footer=False):
    """The y just below the tooltip starting at X, searching from AY + 65.

    AY is where a "Currently Equipped" label sits (72 px above Required Level),
    whether or not this tooltip shows one.
    """
    strip = frame[ay + 65 :, x + 20 : x + 300].astype(int)
    if strip.shape[1] != 280:
        raise ReadError("Move the full tooltip on screen.")
    bright = (strip[1:-1] - strip[:-2]).min(axis=2) > 18
    dark = (strip[1:-1] - strip[2:]).min(axis=2) > 25
    coverage = (bright & dark).mean(axis=1)
    candidates = np.flatnonzero(coverage > 0.94)
    if not len(candidates):
        candidates = _verified_bottom_candidates(frame, x, ay, coverage)
    if not len(candidates):
        # The 1440p display filter softens the one-pixel border. Require a
        # nearly continuous line AND its rounded corner for this softer edge;
        # a bright background or the HUD alone must not stand in for a footer.
        soft = ((strip[1:-1] - strip[:-2]).min(axis=2) > 8) & ((strip[1:-1] - strip[2:]).min(axis=2) > 15)
        candidates = _verified_bottom_candidates(frame, x, ay, soft.mean(axis=1), coverage_min=.94, corner_min=.85)
    if not len(candidates):
        # The game lets a tall tooltip run off the bottom of the screen. Where the
        # frame is the whole screen, its bottom stands in; hover() then requires
        # stats, Required Level and three complete potential lines.
        if allow_clipped_footer and frame.shape[:2] in SCREEN_BOTTOM_FRAMES:
            return frame.shape[0]
        raise ReadError("Show the entire item tooltip, including its bottom edge.")
    return ay + 65 + int(candidates[0]) + 3


def hover_target(frame, pointer, slots):
    """The hovered slot among SLOTS, with the tooltip's bounds, from one frame; no OCR."""
    origin = panel_origin(frame)
    slot = hovered_slot(frame, pointer, origin)
    if slot not in slots:
        if len(slots) == 1:
            raise ReadError("Hover your " + slots[0].replace("_", " ") + " in Equipment.")
        raise ReadError("Hover one of the highlighted items that still needs a scan.")
    return slot, origin, tooltip_bounds(frame, allow_clipped_footer=True)


def _at_screen_bottom(frame, bottom, margin=6):
    return frame.shape[:2] in SCREEN_BOTTOM_FRAMES and frame.shape[0] - bottom <= margin


def hover_capture_ready(first, second, slot, origin, bounds, pointer, allow_cursor_over_text=False):
    """Cheap pre-OCR check that SECOND holds SLOT's finished tooltip.

    The cursor is still on SLOT, and the tooltip content matches FIRST, so it is
    not mid-draw or left over from another item. The tooltip follows the cursor,
    so each frame is compared at its own position. Last, the cursor must not hide
    tooltip text, unless ALLOW_CURSOR_OVER_TEXT (the reader then checks covered stats).
    """
    if hovered_slot(second, pointer, origin) != slot:
        raise ReadError("Hold the cursor over the item until it is captured.")
    x1, ay1, bottom1 = bounds
    x2, ay2, bottom2 = tooltip_bounds(second, allow_clipped_footer=True, near=(x1 + 155, ay1))
    height = bottom1 - ay1
    if height != bottom2 - ay2:
        # A border a few pixels above the screen bottom sits on the HUD and EXP
        # bar, so one frame can find it while the next falls back to the screen
        # bottom. That is the same tooltip, not one still drawing.
        if not (_at_screen_bottom(first, bottom1) and _at_screen_bottom(second, bottom2)):
            raise ReadError("Waiting for the tooltip to finish drawing.")
        height = min(height, bottom2 - ay2)
    top = min(70, ay1, ay2)
    # The tooltip is translucent, so compare its bright text rather than raw
    # colours; star sparkles animate, so allow a small mismatch.
    a = first[ay1 - top : ay1 + height, x1 : x1 + 323].max(axis=2) > 155
    b = second[ay2 - top : ay2 + height, x2 : x2 + 323].max(axis=2) > 155
    if a.shape != b.shape or (a ^ b).sum() > 0.1 * max(1, a.sum()):
        raise ReadError("Waiting for the tooltip to finish drawing.")
    if not allow_cursor_over_text and cursor_over_text(second, x2, ay2, bottom2, pointer):
        raise ReadError(CURSOR_OVER_TEXT)


def mono(image):
    return cv2.cvtColor((image.max(axis=2) > 155).astype(np.uint8) * 255, cv2.COLOR_GRAY2BGR)


# Tooltip text spans these columns from the tooltip's left edge; rows are 6 to 19 px tall.
TEXT_LEFT, TEXT_RIGHT = 15, 310
ROW_MIN, ROW_MAX = 6, 19

# The game's glove cursor around its hotspot, in reader pixels (left, top, right, bottom).
# The glove itself is about 15 x 25; the box allows a couple of pixels either way.
CURSOR_BOX = (-2, -2, 17, 28)
# Columns just past the box are skipped, in case the glove is a little wider than the box.
CURSOR_SPILL = 4
# Text continuing past the cursor shows within this many columns of it.
CURSOR_REACH = 40
CURSOR_OVER_TEXT = ("The cursor is over the tooltip text. Move it up or down on the item, or move "
                    "the Equipment window, so the cursor doesn't cover the item name, stats or potential. "
                    "If it can't be moved off, hold still: it is captured in a few seconds.")


def _text_rows(ink, top, low, columns=6, per_row=2):
    """Text rows in INK (rows of booleans) that overlap rows TOP to LOW: a row is a run
    ROW_MIN to ROW_MAX tall with ink in at least COLUMNS columns, so stray bright pixels of
    a background seen through the tooltip, or of the glove's edge, don't count."""
    ys = np.flatnonzero(ink.sum(axis=1) >= per_row)
    for run in (g for g in np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1) if len(g)):
        first, last = int(run[0]), int(run[-1])
        if ROW_MIN <= last - first + 1 <= ROW_MAX and first < low and last >= top:
            if np.count_nonzero(ink[first : last + 1].any(axis=0)) >= columns:
                return True
    return False


def cursor_over_text(frame, x, ay, bottom, pointer):
    """Whether the cursor hides tooltip text that OCR needs, checked before any OCR.

    A tall tooltip is pushed up against the screen bottom and can open over the cursor,
    which then hides the first letters of a line ("STR" reads as "TR"). Only the name and
    the rows from Required Level down count; the icon and "Currently Equipped" area does not.
    Blank space to the right of a short line is fine: a text row must continue just past
    the cursor, or end right where it starts, to count as hidden.
    """
    if pointer is None:
        return False
    px, py = pointer
    left, top, right, low = px + CURSOR_BOX[0], py + CURSOR_BOX[1], px + CURSOR_BOX[2], py + CURSOR_BOX[3]
    text_left, text_right = x + TEXT_LEFT, x + TEXT_RIGHT
    # Look a row's height above and below, so a line the box only clips is seen whole.
    above, below = max(top - ROW_MAX, ay - 70, 0), min(low + ROW_MAX, bottom, frame.shape[0])
    if right <= text_left or left >= text_right or min(low, below) <= max(top, above):
        return False
    ink = frame[above:below, text_left:text_right].max(axis=2) > 155
    # Rows of the icon and "Currently Equipped" area between the name and Required Level.
    ink[max(0, ay - 48 - above) : max(0, ay + 53 - above)] = False
    a, b = max(left, text_left) - text_left, min(right, text_right) - text_left
    top, low = top - above, low - above
    after = _text_rows(ink[:, b + CURSOR_SPILL : b + CURSOR_SPILL + CURSOR_REACH], top, low, columns=3)
    before = a > 0 and _text_rows(ink[:, max(0, a - 6) : a], top, low, columns=2, per_row=1)
    return bool(after or before)


def row_crop(frame, x, row):
    """A text row of the tooltip at X, as the reader sees it."""
    a, b = row
    return mono(frame[a:b, x + TEXT_LEFT : x + TEXT_RIGHT])


def row_regions(frame, x, top, bottom, split=False, dropped=None):
    """Text rows as (top, bottom). Blocks taller than a row are dropped, or with SPLIT,
    cut at their emptiest row: the mouse cursor on a tooltip's edge joins neighbouring
    rows (e.g. the stars and the name) into one such block. DROPPED, a list, collects
    the (top, bottom) of every dropped block, so a caller can refuse a covered section."""
    counts = (frame[top:bottom, x + TEXT_LEFT : x + TEXT_RIGHT].max(axis=2) > 155).sum(axis=1)
    ys = np.flatnonzero(counts >= 3)
    groups = [g for g in np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1) if len(g)]
    rows = []

    def add(first, last):
        height = last - first + 1
        if ROW_MIN <= height <= ROW_MAX:
            rows.append((top + first - 2, top + last + 3))
        elif split and height > ROW_MAX:
            inner = np.arange(first + ROW_MIN, last - ROW_MIN + 1)
            cut = int(inner[np.argmin(counts[inner])])
            add(first, cut - 1)
            add(cut + 1, last)
        elif dropped is not None and height > ROW_MAX:
            dropped.append((top + first, top + last + 1))

    for group in groups:
        add(int(group[0]), int(group[-1]))
    # With SPLIT, also keep the padded top inside the frame; without it, rows are exactly as before.
    return [(max(0, a), b) for a, b in rows] if split else rows


def capabilities(slot, name, potential, stats, text):
    from flaming.item_database import lookup

    data = lookup(name, slot)
    layout = read_payload_json("src/flaming_data/equipment_layout.json")["slots"][slot]
    flame = layout.get("flameable", True)
    if slot == "medal":
        # Ordinary medals are not flameable. New/unlisted medals require
        # positive tooltip evidence, never a guess.
        flame = bool(stats) or name.casefold() == "immortal legacy" or bool(data and data.get("flameable"))
    elif data:
        flame = data["flameable"]
    if "bonusstatscantenhance" in re.sub(r"[^a-z]", "", text.lower()):
        flame = False
    plain = re.sub(r"[^a-z]", "", text.lower())
    cube = True if potential else (False if "potentialcantenhance" in plain or not layout.get("cubeable") else None)
    if slot == "badge":
        cube = name.casefold() in ("ghost ship exorcist", "sengoku hakase badge", "sengoku badge")
    return {"flameable": flame, "cubeable": cube}


def parse_bonus_detail(text):
    text = re.sub(r"^Required\s+Level", "Reduced level requirement", text.strip(), flags=re.I)
    dual = re.fullmatch(r"(STR|DEX|INT|LUK)\s*,\s*(STR|DEX|INT|LUK)\s*\+\s*(\d+)", text, re.I)
    if dual:
        return [parse_stat(name + "+" + dual[3]) for name in (dual[1], dual[2])]
    return [parse_stat(text)]


def _resolve_item_name(reader, frame, x, ay, name_row, name, confidence):
    if confidence < 0.94 or not name.strip():
        # Read a difficult title alone, without the batch's narrower stat rows.
        # Preserve antialiasing in one pass; do not relax identity confidence.
        native = frame[ay - 70 : ay - 48, x + 15 : x + 310]
        for candidate in (name_row, native):
            retry_name, retry_confidence = reader([candidate], use_cache=False)[0]
            if retry_confidence >= 0.94 and retry_name.strip():
                name, confidence = retry_name, retry_confidence
                break
    if confidence < 0.94 or not name.strip():
        raise ReadError("Item name is not clear. Keep the tooltip unobstructed.")
    return name, confidence


COVERED_STAT = "The cursor is covering a stat line. Hover the item again with the cursor off the tooltip text."
# OCR sometimes drops the space in two-word labels ("MaxMP +150"); such a line is still a stat.
STAT_LABEL = (
    r"(STR|DEX|INT|LUK|All\s*Stats?|Max\s*HP|Max\s*MP|Attack\s*Power|Magic\s*ATT|Defense|Speed|Jump|Damage"
    r"|Boss\s*Damage)"
)
STAT_ROW = STAT_LABEL + r"\s*[+:]"
_STAT_VALUE = r"[+-]\s*\d+\s*%?"


def stat_row(text):
    """A stat row's meaning: its label, total and breakdown parts; spacing is ignored.

    A breakdown such as "(150 +255 +3000)" must add up to the total, so a reading that
    drops a digit inside it ("+3405 (150 +255 +000)") is unreadable, not a different value.
    """
    # OCR can drop the total's "+" after a colon ("LUK:282") or the breakdown's closing
    # ")"; the breakdown must still add up, so neither loses a digit unnoticed.
    match = re.fullmatch(STAT_LABEL + r"\s*:?\s*([+-]?\s*\d+\s*%?)\s*(?:\((.*?)\)?)?", text.strip(), re.I)
    if not match:
        raise ReadError("Not a stat row: " + text)

    def number(value):
        return int(re.sub(r"[\s%+]", "", value))

    total = number(match[2])
    percent = match[2].rstrip().endswith("%")
    parts = ()
    if match[3] is not None:
        found = re.fullmatch(r"\s*(\d+\s*%?)((?:\s*" + _STAT_VALUE + r")+)\s*", match[3])
        if not found:
            raise ReadError("Stat breakdown is unclear: " + text)
        values = [found[1]] + re.findall(_STAT_VALUE, found[2])
        # A percent row's parts may lack their own "%" (a base of "0"); a flat row's never carry one.
        if not percent and any(value.rstrip().endswith("%") for value in values):
            raise ReadError("Stat breakdown units disagree: " + text)
        parts = tuple(number(value) for value in values)
        if sum(parts) != total:
            raise ReadError("Stat breakdown does not add up: " + text)
    label = re.sub(r"\s+", "", match[1]).casefold()
    return ("allstats" if label == "allstat" else label), total, percent, parts


def _is_stat_row(text):
    try:
        stat_row(text)
    except ReadError:
        return False
    return True


def stat_row_variants(crop):
    """Fresh reads for an uncertain stat row. The padded crop alone can misread a long
    row (issue 32: "+3000)" as "+000"); a doubled copy of the same pixels reads it well."""
    double = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
    return [padded(crop), padded(double)]


def _cyan(region):
    blue, green, red = [v.astype(int) for v in cv2.split(region)]
    return (blue > 115) & (green > 130) & (red < 135) & (green > red + 40) & (blue > red + 35)


def _scan_stat_rows(frame, x, reader, rows, readings, result, dropped=()):
    """Read the stat section. Also returns whether a stat line looks covered (by the
    cursor): the caller must then fail the scan unless the expanded Bonus Stats lines
    supply the flame, or the stat would be saved as a complete scan without it."""
    stats, attack_totals, stat_rows, in_stats, covered = [], {}, 0, True, False
    section_top, section_end, stat_span = None, frame.shape[0], None
    for (a, b), (text, confidence) in zip(rows, readings[1:], strict=True):
        level = re.search(r"Required\s*Level\s*(Lv\.?\s*.*)", text, re.I)
        if level:
            from flaming.item_tooltip import parse_level

            def level_values(value):
                found = re.search(r"Required\s*Level\s*(Lv\.?\s*.*)", value, re.I)
                if not found:
                    raise ReadError("Missing Required Level label")
                parse_level(found[1])
                # Optional punctuation in Lv. can differ between reads, but
                # the effective level, base level and reduction must all agree.
                return tuple(map(int, re.findall(r"\d+", found[1])))

            (text, confidence), accepted = verify(
                reader, row_crop(frame, x, (a, b)), (text, confidence), level_values,
            )
            if not accepted:
                raise ReadError("Required level is unclear; scan again")
            level = re.search(r"Required\s*Level\s*(Lv\.?\s*.*)", text, re.I)
            result["required_level"] = parse_level(level[1])
            section_top = b
            continue  # Its level-reduction flame, e.g. "(200 - 25)", is cyan but not a covered stat.
        if in_stats and re.search(r"Bonus Stats|Potential|Check the enhancement|Interact/Harvest|Soul\s*:|Star\s*Force",
                                  text, re.I):
            in_stats = False
            section_end = a
        region = frame[a:b, x + 15 : x + 310]
        cyan = _cyan(region)
        is_stat = in_stats and re.match(STAT_ROW, text, re.I)
        if is_stat:
            section_top = a if section_top is None else section_top
            stat_span = (stat_span[0] if stat_span else a, b)
        if in_stats and section_top is not None and not is_stat and cyan.sum() >= 4:
            covered = True  # Flame text (e.g. "+4%") on a line that no longer reads as a stat.
            continue
        if is_stat:
            crop = mono(region)
            reading = (text, confidence)
            # Retry crops are only read when the first reading is uncertain.
            variants = stat_row_variants(crop) if confidence < AUTO_CONFIDENCE else []
            (text, confidence), accepted = verify(reader, crop, reading, stat_row, variants=variants)
            if not accepted and not _is_stat_row(reading[0]):
                # Never stricter than the plain text check: a reading stat_row can't parse,
                # such as a tooltip whose parts don't add up to its total, falls back to it.
                (text, confidence), accepted = verify(reader, crop, reading)
            if not accepted:
                raise ReadError("Stat row is unclear or readings disagree: " + text)
            stat_rows += 1
            match = re.match(r"(Attack\s*Power|Magic\s*ATT)\s*\+\s*(\d+)", text, re.I)
            if match and confidence >= 0.90:
                attack_totals["MATT" if match[1].lower().startswith("magic") else "ATT"] = int(match[2])
            if cyan.sum() >= 4:
                crop = cv2.cvtColor(cyan.astype(np.uint8) * 255, cv2.COLOR_GRAY2BGR)
                value, quality = reader([crop])[0]
                label = re.split(r"\s*[+:]", text, maxsplit=1)[0]
                (value, quality), accepted = verify(reader, crop, (value, quality), lambda value: parse_stat(label + value))
                if not accepted:
                    raise ReadError("Flame bonus not clear: " + text)
                stats.append(asdict(parse_stat(label + value)))
    # The cursor can join lines into one tall block, which row_regions drops. Graphics
    # such as a medal's title banner are also tall (and its glow has a few cyan
    # pixels), so only a block between stat lines, or one carrying a flame's worth of
    # cyan text on a flamed item, is a covered stat. The smallest flame, "+1", is 16 px.
    for top, bottom in dropped:
        if section_top is None or not section_top <= top < section_end:
            continue
        between = stat_span is not None and stat_span[0] < top < stat_span[1]
        flame_text = bool(stats) and _cyan(frame[top:bottom, x + 15 : x + 310]).sum() >= 16
        if between or flame_text:
            covered = True
    return stats, attack_totals, stat_rows, covered


def _bonus_detail_crops(frame, x, texts, rows, start):
    crops = []
    for j in range(start, len(rows)):
        if re.search(r"Potential|Exceptional|Star Force|Soul", texts[j], re.I):
            break
        a, b = rows[j]
        for left, right in ((26, 164), (181, 312)):
            crop = mono(frame[a:b, x + left : x + right])
            if np.count_nonzero(crop[:, :, 0]) >= 4:
                crops.append(crop)
    return crops


def _bonus_stats_detail(frame, x, reader, texts, rows):
    """Expanded tooltips list flame lines separately. Read each column, avoiding
    the cursor over total-stat labels and summing dual-stat and single lines."""
    for i, text in enumerate(texts):
        if not re.fullmatch(r"Bonus\s+Stats", text.strip(), re.I):
            continue
        detail_crops = _bonus_detail_crops(frame, x, texts, rows, i + 1)
        if not detail_crops or len(detail_crops) > 4:
            raise ReadError("Bonus Stats details are incomplete. Move the cursor away from the tooltip.")
        totals = {}
        for crop, reading in zip(detail_crops, reader(detail_crops), strict=True):
            (text, quality), accepted = verify(reader, crop, reading, parse_bonus_detail)
            if not accepted:
                raise ReadError("Bonus Stats detail is unclear. Move the cursor away from the tooltip.")
            for stat in parse_bonus_detail(text):
                key = (stat.name, stat.percent)
                totals[key] = totals.get(key, 0) + stat.value
        return [{"name": name, "value": value, "percent": percent} for (name, percent), value in totals.items()]
    return None


def _potential_tier(frame, x, a, b):
    bullet = frame[a:b, x + 15 : x + 23]
    pixels = bullet.reshape(-1, 3).astype(int)
    colored = pixels[(pixels.max(axis=1) > 180) & (np.ptp(pixels, axis=1) > 65)]
    if not len(colored):
        return None
    blue, green, red = np.median(colored, axis=0)
    if green > red + 10 and green > blue + 50:
        return "Legendary"
    if red > 180 and green > 150 and blue < 130:
        return "Unique"
    if red > 140 and blue > 140:
        return "Epic"
    return "Rare"


def _read_potential(frame, x, reader, readings, rows, name):
    """The potential header and lines use a colored bullet, not a letter here."""
    for i, (text, confidence) in enumerate(readings[1:]):
        found = re.search(r"Potential\s*:\s*(Rare|Epic|Unique|Legendary)", text, re.I)
        if not found:
            continue
        if confidence < 0.90:
            raise ReadError("Potential tier is unclear. Hold the tooltip still.")
        rank = found[1].title()
        lines, tiers = [], []
        for j in range(i + 1, min(i + 4, len(rows))):
            a, b = rows[j]
            text, confidence = readings[j + 1]
            tier = _potential_tier(frame, x, a, b)
            if tier is None:
                break
            def potential_text(value):
                return re.sub(r"\s+", "", re.sub(r"^[\s\u25a0\u2022\-]+", "", value)).casefold()
            if re.search(r"\d", text):
                (text, confidence), accepted = verify(
                    reader, mono(frame[a:b, x + 26:x + 310]), (text, confidence), potential_text,
                )
            else:
                # Text-only skill-granting potentials retain their existing gate.
                if confidence < 0.90:
                    text, confidence = reader([mono(frame[a:b, x + 26:x + 310])], use_cache=False)[0]
                accepted = confidence >= 0.90
            if not accepted or "..." in text or "\u2026" in text:
                raise ReadError("A potential line is unclear or truncated. Expand the tooltip and scan again.")
            lines.append(re.sub(r"^[\s\u25a0\u2022\-]+", "", text))
            tiers.append(tier)
        if len(lines) not in (2, 3):
            raise ReadError("Potential lines are incomplete. Keep the entire tooltip visible.")
        return {
            "kind": "potential",
            "item": name,
            "rank": rank,
            "lines": lines,
            "line_tiers": tiers,
            "source": "equipped_tooltip",
            "status": "scanned",
        }
    return None


def _read_starforce(frame, slot, full):
    from starforce.vision import read

    try:
        return read(frame)
    except ReadError as exc:
        # Missing stars must not turn into zero stars.
        if (
            "starforce" in re.sub(r"[^a-z]", "", full.lower())
            and "enhance" in full.lower()
            or slot in ("medal", "badge", "pocket", "android", "secondary", "emblem")
        ):
            return {"status": "not_applicable"}
        return {"status": "unavailable", "error": str(exc)}


def _apply_slot_capabilities(result, slot, name, stats, full):
    if not slot:
        return
    result.update(slot=slot, **capabilities(slot, name, result.get("potential"), stats, full))
    if result["flameable"] is False:
        result.pop("stats", None)


def _ring_level(readings, name, reader=None, crops=None):
    if name.strip() not in ("Continuous Ring", "Ring of Restraint", "Weapon Jump Ring"):
        return None
    for index, (text, quality) in enumerate(readings[1:], 1):
        match = re.fullmatch(r"Lv\.?\s*(\d)", text.strip())
        if match and 1 <= int(match[1]) <= 6:
            accepted = quality >= 0.97
            if reader is not None and not accepted:
                (text, quality), accepted = verify(reader, crops[index], (text, quality))
            if accepted:
                return int(match[1])
    return None


def hover(frame, reader, slot=None):
    x, ay, bottom = tooltip_bounds(frame, allow_clipped_footer=True)
    clipped_footer = bottom == frame.shape[0]
    name_row = mono(frame[ay - 70 : ay - 48, x + 15 : x + 310])
    dropped = []
    rows = row_regions(frame, x, ay + 53, bottom - (4 if clipped_footer else 12), dropped=dropped)
    crops = [name_row] + [row_crop(frame, x, row) for row in rows]
    readings = reader(crops)
    name, confidence = _resolve_item_name(reader, frame, x, ay, name_row, *readings[0])
    result = {"kind": "hover", "item": name.strip(), "source": "equipped_tooltip", "errors": []}
    texts = [text for text, _ in readings[1:]]
    full = "\n".join(texts)
    stats, attack_totals, stat_rows, covered = _scan_stat_rows(frame, x, reader, rows, readings, result, dropped)
    detail_stats = _bonus_stats_detail(frame, x, reader, texts, rows)
    if detail_stats is not None:
        stats = detail_stats
        stat_rows = max(stat_rows, 1)
    elif covered:
        raise ReadError(COVERED_STAT)
    potential = _read_potential(frame, x, reader, readings, rows, name)
    if potential:
        result["potential"] = potential
    if clipped_footer:
        potential = result.get("potential") or {}
        if len(potential.get("lines", [])) != 3 or not stat_rows or not result.get("required_level"):
            raise ReadError("Tooltip is clipped. Show all stats and three complete potential lines.")
    if slot == "weapon" and attack_totals:
        result["weapon_attack"] = attack_totals
    if stat_rows:
        result["stats"] = stats
    result["starforce"] = _read_starforce(frame, slot, full)
    _apply_slot_capabilities(result, slot, name, stats, full)
    ring_level = _ring_level(readings, name, reader, crops)
    if ring_level:
        result["ring_level"] = ring_level
    result["readings"] = texts
    return result


def hover_icon(frame):
    """The hovered item's 34 x 34 icon from its tooltip, as PNG bytes."""
    from utils.image_files import encode_png

    x, ay, _ = tooltip_bounds(frame, allow_clipped_footer=True)
    icon = frame[ay - 27 : ay + 49, x + 19 : x + 95]
    return encode_png(cv2.resize(icon, (34, 34), interpolation=cv2.INTER_AREA))


def icons(frame, result):
    """PNG icons that equipment_save.save stores for RESULT, cut from its frame."""
    from utils.image_files import encode_png

    if result["kind"] == "equipment":
        return {
            slot: encode_png(frame[y : y + h, x : x + w])
            for slot, reading in result["slots"].items()
            for x, y, w, h in [reading["icon_box"]]
        }
    return {result["slot"]: hover_icon(frame)}
