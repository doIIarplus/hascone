import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import hover_queue
from equipment_scan import hover_capture_ready, hover_target, tooltip_bounds
from flaming.stats import ReadError

FIXTURES = Path(__file__).parent / "fixtures/equipment_hover"
HAT = (1175, 240)


def frame(slot):
    return cv2.imread(str(FIXTURES / (slot + ".png")))


def ready(first, second, slots, pointers):
    slot, origin, bounds = hover_target(first, pointers[0], slots)
    hover_capture_ready(first, second, slot, origin, bounds, pointers[1])
    return slot


def test_settled_hat_tooltip_is_ready():
    image = frame("hat")
    assert ready(image, image.copy(), ["hat"], (HAT, HAT)) == "hat"
    assert ready(image, image.copy(), ["gloves", "hat"], (HAT, HAT)) == "hat"


def test_wrong_slot_or_moving_cursor_is_not_ready():
    image = frame("hat")
    with pytest.raises(ReadError, match="Hover your gloves"):
        ready(image, image.copy(), ["gloves"], (HAT, HAT))
    with pytest.raises(ReadError, match="highlighted"):
        ready(image, image.copy(), ["gloves", "top"], (HAT, HAT))
    with pytest.raises(ReadError):
        ready(image, image.copy(), ["hat"], (HAT, (600, 200)))


def test_tooltip_that_moved_with_the_cursor_is_ready():
    image = frame("hat")
    moved = np.roll(image, (2, 3), axis=(0, 1))
    ready(image, moved, ["hat"], (HAT, (HAT[0] + 3, HAT[1] + 2)))


def test_changing_tooltip_is_not_ready():
    image = frame("hat")
    x, ay, bottom = tooltip_bounds(image, allow_clipped_footer=True)
    changed = image.copy()
    changed[ay + 60 : bottom - 20, x + 20 : x + 300] = 255 - changed[ay + 60 : bottom - 20, x + 20 : x + 300]
    with pytest.raises(ReadError, match="finish drawing"):
        ready(image, changed, ["hat"], (HAT, HAT))


def test_border_at_screen_bottom_found_in_one_frame_only_is_ready():
    # A tall tooltip whose bottom border lands on the 1080p HUD and EXP bar: the
    # border is found in one frame and hidden in the next. Neither may stall the scan.
    image = frame("hat")
    bottom = tooltip_bounds(image)[2]
    shift = 1080 - 2 - bottom
    low = np.zeros_like(image)
    low[shift:] = image[:-shift]
    assert tooltip_bounds(low)[2] == 1078
    hidden = low.copy()
    hidden[1072:] = hidden[1071]
    with pytest.raises(ReadError, match="bottom edge"):
        tooltip_bounds(hidden)
    assert tooltip_bounds(hidden, allow_clipped_footer=True)[2] == 1080
    pointer = (HAT[0], HAT[1] + shift)
    assert ready(low, hidden, ["hat"], (pointer, pointer)) == "hat"
    assert ready(hidden, low, ["hat"], (pointer, pointer)) == "hat"
    # Mid-screen tooltips still need matching heights.
    with pytest.raises(ReadError, match="finish drawing"):
        hover_capture_ready(image, image.copy(), "hat", hover_target(image, HAT, ["hat"])[1],
                            (*tooltip_bounds(image)[:2], bottom - 30), HAT)


def _wait(character):
    for _ in range(200):
        if not hover_queue.status(character)["pending"]:
            return hover_queue.status(character)
        time.sleep(0.01)
    raise AssertionError("queue did not drain")


def test_queue_saves_clean_reads_and_reports_failures(monkeypatch):
    import reader

    saved = []
    results = {"hat": {"kind": "hover", "item": "Hat", "errors": []}, "top": {"kind": "hover", "errors": ["unclear"]}}

    def read(frame, mode):
        slot = mode.split(":")[1]
        if slot == "shoes":
            raise ReadError("Tooltip is clipped")
        return dict(results[slot])

    monkeypatch.setattr(reader, "read", read)
    hover_queue.reset("c1")
    start = hover_queue.status("c1")
    for slot in ("hat", "top", "shoes"):
        hover_queue.submit("c1", slot, None, lambda c, r: saved.append((c, r["item"], r["slot_verified"])))
    state = _wait("c1")
    assert saved == [("c1", "Hat", True)]
    assert state["done"] == ["hat"]
    assert state["failed"] == {"top": "unclear", "shoes": "Tooltip is clipped"}
    # Every ended read is counted, failures too, and a reset doesn't rewind the counters.
    assert (state["finished"] - start["finished"], state["failures"] - start["failures"]) == (3, 2)
    hover_queue.reset("c1")
    after = hover_queue.status("c1")
    assert (after["pending"], after["done"], after["failed"]) == ([], [], {})
    assert (after["finished"], after["failures"]) == (state["finished"], state["failures"])


def test_hover_watch_captures_and_queues(monkeypatch):
    import app
    import capture

    image = frame("hat")
    queued = []
    monkeypatch.setattr(capture, "pointer", lambda window: HAT)
    monkeypatch.setattr(capture, "frame", lambda window: image.copy())
    monkeypatch.setattr(hover_queue, "submit", lambda character, slot, frame, save: queued.append((character, slot)))
    app.generation += 1
    app.perform({"character": "c2", "mode": "hover:hat", "slot": "hat", "window": 1, "watch": True}, app.generation, "", 0)
    assert app.job["status"] == "captured"
    assert queued == [("c2", "hat")]


def test_hover_any_captures_whichever_remaining_slot_is_hovered(monkeypatch):
    import app
    import capture

    image = frame("hat")
    queued = []
    monkeypatch.setattr(capture, "pointer", lambda window: HAT)
    monkeypatch.setattr(capture, "frame", lambda window: image.copy())
    monkeypatch.setattr(hover_queue, "submit", lambda character, slot, frame, save: queued.append(slot))
    app.generation += 1
    body = {"character": "c3", "mode": "hover:any", "slots": ["gloves", "hat"], "window": 1, "watch": True}
    app.perform(body, app.generation, "", 0)
    assert app.job["status"] == "captured" and app.job["slot"] == "hat"
    assert queued == ["hat"]


def test_cursor_over_tooltip_text_is_caught_before_ocr(monkeypatch):
    # The belt's tooltip opened over the cursor, whose glove hides the "I" of "INT".
    from equipment_scan import CURSOR_OVER_TEXT, cursor_over_text

    image = frame("dreamy_belt")
    x, ay, bottom = tooltip_bounds(image, allow_clipped_footer=True)
    assert cursor_over_text(image, x, ay, bottom, (334, 318))
    assert cursor_over_text(image, x, ay, bottom, (400, 318))
    # Past the end of every line it spans, the cursor hides nothing.
    assert not cursor_over_text(image, x, ay, bottom, (520, 318))
    # The icon area, left of the text, past the tooltip, or no pointer: nothing hidden.
    assert not cursor_over_text(image, x, ay, bottom, (334, 200))
    assert not cursor_over_text(image, x, ay, bottom, (x - 14, 318))
    assert not cursor_over_text(image, x, ay, bottom, (100, 100))
    assert not cursor_over_text(image, x, ay, bottom, None)
    # Stray bright pixels (background through the tooltip, the glove's edge) are not text.
    speckled = image.copy()
    speckled[300:340:7, 540:600:9] = 255
    assert not cursor_over_text(speckled, x, ay, bottom, (520, 318))
    # The hat's tooltip opens below the cursor, as it does away from the screen edge.
    hat = frame("hat")
    assert not cursor_over_text(hat, *tooltip_bounds(hat), HAT)
    # A capture with the cursor over text waits, and says how to fix it. (The slot check
    # is stubbed: here the tooltip opened over the hovered slot, as at the screen bottom.)
    import equipment_scan

    monkeypatch.setattr(equipment_scan, "hovered_slot", lambda *args: "hat")
    hx, hay, hbottom = tooltip_bounds(hat)
    with pytest.raises(ReadError, match="cursor is over the tooltip text") as caught:
        hover_capture_ready(hat, hat.copy(), "hat", hover_target(hat, HAT, ["hat"])[1],
                            (hx, hay, hbottom), (hx + 2, hay + 150))
    assert str(caught.value) == CURSOR_OVER_TEXT


def test_cursor_that_cannot_leave_the_text_is_captured_after_a_wait(monkeypatch):
    # A tooltip can open over the cursor wherever it is on the item; that must not block it for good.
    import capture
    import equipment_scan
    import scan_steps

    hat = frame("hat")
    x, ay, _ = tooltip_bounds(hat)
    over_text = (x + 2, ay + 150)
    monkeypatch.setattr(equipment_scan, "hovered_slot", lambda *args: "hat")
    monkeypatch.setattr(scan_steps, "_frame", lambda body: (hat.copy(), 1))
    monkeypatch.setattr(capture, "pointer", lambda window: over_text)
    clock = [100.0]
    monkeypatch.setattr(scan_steps.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(scan_steps, "_cursor_wait", None)
    body = {"mode": "hover:hat", "window": 1, "slots": ["hat"]}
    for step in (0, 0.5, 0.5, 0.5):
        clock[0] += step
        with pytest.raises(ReadError, match="cursor is over the tooltip text"):
            scan_steps.hover_step(body)
    # Moving away (no refusal for over a second) starts the wait again.
    clock[0] += 2
    with pytest.raises(ReadError, match="cursor is over the tooltip text"):
        scan_steps.hover_step(body)
    for _ in range(8):
        clock[0] += 0.5
        try:
            slot, _, _ = scan_steps.hover_step(body)
            break
        except ReadError:
            continue
    else:
        raise AssertionError("never captured")
    assert slot == "hat" and clock[0] - 102.5 >= scan_steps.CURSOR_GRACE
    assert scan_steps._cursor_wait is None
