"""Capture-side scan steps: screenshots and quick image checks, no OCR.

The desktop app runs these in the scanner process (see scan_worker), so OpenCV
and Windows.Graphics.Capture load only while scanning. Each step returns only
the frame it accepted; frames it rejects never leave the scanner.
"""

import base64
import time


def _frame(body):
    """A reader-sized client frame and its cursor divisor."""
    import capture
    from game_resolution import normalize_scan

    return normalize_scan(capture.frame(body["window"]), body["mode"])


def _pointer(body, scale):
    import capture
    from game_resolution import scan_point

    return scan_point(capture.pointer(body["window"]), scale)


# How long a finished tooltip may wait for the cursor to leave its text. Where the tooltip
# opens over the cursor at every spot on the item, the capture then goes ahead, and the
# reader's covered-stat check decides; the wait must never block an item for good.
CURSOR_GRACE = 4.0
# (slot, first, latest) monotonic times of captures refused only for the cursor over
# text. A gap of over a second (the cursor moved away) starts the wait again.
_cursor_wait = None


def hover_step(body):
    """Look once for a hovered item's finished tooltip: (slot, frame, icons).

    "hover:any" accepts whichever of body["slots"] is hovered, in any order.
    """
    global _cursor_wait
    import capture
    from equipment_scan import CURSOR_OVER_TEXT, hover_capture_ready, hover_icon, hover_target
    from flaming.stats import ReadError
    from game_resolution import scan_point

    requested = body["mode"].split(":")[1]
    slots = body["slots"] if requested == "any" else [requested]
    # Check one frame cheaply; only a promising one gets a second frame.
    raw_pointer = capture.pointer(body["window"])
    first, scale = _frame(body)
    slot, origin, bounds = hover_target(first, scan_point(raw_pointer, scale), slots)
    second, scale = _frame(body)
    pointer = _pointer(body, scale)
    now = time.monotonic()
    if _cursor_wait is not None and (_cursor_wait[0] != slot or now - _cursor_wait[2] > 1.0):
        _cursor_wait = None
    waited = _cursor_wait is not None and now - _cursor_wait[1] >= CURSOR_GRACE
    try:
        hover_capture_ready(first, second, slot, origin, bounds, pointer, allow_cursor_over_text=waited)
    except ReadError as exc:
        if str(exc) == CURSOR_OVER_TEXT:
            _cursor_wait = (slot, _cursor_wait[1] if _cursor_wait else now, now)
        raise
    _cursor_wait = None
    return slot, second, {slot: hover_icon(second)}


def quanah_step(body, previous=None):
    """Look once for a finished event-item tooltip: (frame, signature, Required Level position).

    Two frames must show the same tooltip, so it is not mid-draw; a tooltip
    matching PREVIOUS (the last capture) is skipped while it stays hovered.
    Returns (None, None, None) when no tooltip is visible, so hovering the same item
    again after moving away captures it again (and the page flags the duplicate).
    """
    from flaming.item_tooltip import level_anchors
    from flaming.stats import ReadError
    from quanah.vision import anchor_of, locate, same_tooltip, signature

    first, _ = _frame(body)
    if not level_anchors(first):
        return None, None, None
    box = locate(first)
    mark = signature(first, box)
    if same_tooltip(mark, previous):
        raise ReadError("Captured. Hover the next item.")
    second, _ = _frame(body)
    again = locate(second)
    if not same_tooltip(mark, signature(second, again)):
        raise ReadError("Waiting for the tooltip to finish drawing.")
    # The OCR step reads the tooltip chosen here, by its Required Level position.
    return second, mark, anchor_of(again)


def character_step(body, info):
    """Two matching frames of a character panel: (frame, HEXA matrix or None)."""
    from scouter import capture_ready

    first, scale = _frame(body)
    crops = capture_ready.regions(first, body["mode"], _pointer(body, scale), info)
    time.sleep(0.15)
    second, scale = _frame(body)
    capture_ready.stable(crops, capture_ready.regions(second, body["mode"], _pointer(body, scale), info))
    if body["mode"] == "hexa":
        from scouter.hexa_scan import read_matrix

        return second, read_matrix(second)
    return second, None


def acquire(body):
    """The frame to read, from the game or an uploaded screenshot: (image, pointer, scale).

    Hover steps check that the expected slot stayed hovered across the capture.
    """
    from game_resolution import normalize_scan, scan_point

    if body.get("image"):
        import cv2
        import numpy as np

        image = cv2.imdecode(
            np.frombuffer(base64.b64decode(body["image"], validate=True), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        image, scale = normalize_scan(image, body["mode"])
        return image, None, scale
    import capture

    mode = body["mode"]
    raw_pointer = capture.pointer(body["window"]) if mode.startswith(("hover:", "tooltip:")) else None
    image, scale = _frame(body)
    before_pointer = scan_point(raw_pointer, scale)
    if mode.startswith("hover:"):
        from equipment_scan import hovered_slot

        expected = mode.split(":")[1]
        if hovered_slot(image, before_pointer) != expected or hovered_slot(image, _pointer(body, scale)) != expected:
            raise ValueError("Hover your " + expected.replace("_", " ") + " in Equipment.")
    return image, before_pointer, scale


def verify(body, image, before_pointer, info):
    """Check, after reading IMAGE, that the cursor is still on the requested item or stat row."""
    mode = body["mode"]
    pointer = _pointer(body, body.get("_scan_scale", 1))
    if mode.startswith("hover:"):
        from equipment_scan import hovered_slot

        expected = mode.split(":")[1]
        if hovered_slot(image, pointer) != expected:
            raise ValueError("The cursor moved before the reading finished. Hold it over " + expected + ".")
    elif mode.startswith("tooltip:"):
        from scouter.vision import verify_hover

        stat = {"mainStat": info["main"], "subStat": info["sub"], "ssubStat": info.get("sub2"),
                "atk": "MATT" if info["main"] == "INT" else "ATT"}[mode.split(":")[1]]
        verify_hover(image, before_pointer, stat)
        verify_hover(image, pointer, stat)
    elif mode == "weapon":
        from equipment_scan import hovered_slot

        if hovered_slot(image, pointer) != "weapon":
            raise ValueError("Hover your equipped weapon.")


def render(image, mode, result):
    """The review preview as PNG, and for gear the icons that saving it stores."""
    from utils.image_files import encode_png

    icons = {}
    if mode == "equipment" or mode.startswith("hover:"):
        from equipment_scan import icons as cut_icons

        icons = cut_icons(image, result)
    return encode_png(image), icons
