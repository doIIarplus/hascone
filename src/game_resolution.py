"""Client validation and panel-scale normalization for the UI readers."""
from functools import lru_cache

import cv2
import numpy as np

from utils.payload_data import read_payload_bytes

SUPPORTED_SIZES = ((2560, 1440), (1920, 1080), (1366, 768))
RESOLUTION_HELP = "Use 2560 x 1440 with Default Ratio (Filter Applied), 1920 x 1080 with Default or Ideal Ratio, or 1366 x 768 with Ideal Ratio."


def validate_frame(image):
    if image is None or image.ndim != 3 or image.shape[2] != 3 or (image.shape[1], image.shape[0]) not in SUPPORTED_SIZES:
        raise ValueError(RESOLUTION_HELP)


@lru_cache(maxsize=8)
def _reference(path):
    return cv2.imdecode(np.frombuffer(read_payload_bytes(path), np.uint8), cv2.IMREAD_GRAYSCALE)


def _unstretch_1080(image):
    """The 1366 x 768 UI that Default Ratio stretched to 1920 x 1080.

    Measured on 1080p captures of both Default Ratio settings: the game scales
    its 1366 x 768 UI uniformly by 1080 / 768, which is 1920.9 px wide, and
    crops the excess evenly from both sides. Sampling with that exact mapping
    keeps 1 px glyph strokes aligned across the whole window; resizing to
    1366 x 768 drifts by half a pixel at the right edge and breaks the
    "Currently Equipped" match on comparison tooltips. Bicubic restores glyphs
    closest to Ideal Ratio's for both the filtered and unfiltered stretch.
    """
    scale = 1080 / 768
    shift = (1366 - 1920 / scale) / 2
    matrix = np.float32([[1 / scale, 0, .5 / scale - .5 + shift], [0, 1 / scale, .5 / scale - .5]])
    return cv2.warpAffine(image, matrix, (1366, 768), flags=cv2.INTER_CUBIC)


def normalize_scan(image, mode):
    """Return a reader-sized UI and its cursor divisor.

    1440p Default Ratio (Filter Applied) and 1080p Default Ratio (either
    filter setting) are stretched 1366 x 768 UIs and come back at that size;
    Ideal Ratio frames come back unchanged. Select scale from the requested
    panel, not the HUD: some game windows keep their native size. Do not
    resample the 768p path. Previews, pointers, OCR and saved equipment icon
    crops all use the resulting coordinate system.
    """
    validate_frame(image)
    if image.shape[:2] not in ((1440, 2560), (1080, 1920)):
        return image, 1
    reference = _reference(_reference_path(mode))
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if image.shape[0] == 1080:
        # Ideal Ratio matches as captured: skip the warp, which every poll would otherwise pay.
        native = _match(gray, reference)
        if native >= .94:
            return image, 1
        stretched = _unstretch_1080(image)
        if _match(cv2.cvtColor(stretched, cv2.COLOR_BGR2GRAY), reference) < max(native, .94):
            return image, 1
        if mode.startswith("hexa"):
            stretched = _sharpen_badges(stretched)
        return stretched, 1080 / 768
    # Default Ratio (Filter Applied) stretches a 1366 x 768 UI to the client.
    # Its horizontal scale is slightly different from its vertical scale. A
    # uniform 1.875 divisor drifts across the window and damages small glyphs.
    filtered = cv2.resize(image, (1366, 768), interpolation=cv2.INTER_LINEAR)
    samples = (gray, cv2.cvtColor(filtered, cv2.COLOR_BGR2GRAY), gray[::2, ::2])
    scores = [_match(sample, reference) for sample in samples]
    best = int(np.argmax(scores))
    if best == 0 or scores[best] < .94:
        return image, 1
    if best == 1:
        if mode.startswith("hexa"):
            filtered = _sharpen_badges(filtered)
        return filtered, (2560 / 1366, 1440 / 768)
    normalized = np.zeros_like(image)
    normalized[:720, :1280] = image[::2, ::2]
    return normalized, 2


def _sharpen_badges(image):
    """Restore the tiny HEXA badge edges softened by a Default Ratio stretch.

    The reader still requires exact digit glyphs, including zero; uncertain
    badges continue to use the hover fallback.
    """
    return cv2.addWeighted(image, 2, cv2.GaussianBlur(image, (3, 3), .6), -1, 0)


def _match(sample, reference):
    return float(cv2.matchTemplate(sample, reference, cv2.TM_CCOEFF_NORMED).max())


def _reference_path(mode):
    if mode.startswith("shine:"):
        return "images/window/scouter/vi_header.png"
    if mode == "equipment" or mode.startswith("hover:"):
        return "images/window/equipment/windows_title.png"
    if mode == "quanah":
        # Inventory hovers have no Equipment window; every item tooltip has this label.
        return "images/window/equipment/required_level.png"
    if mode == "weapon":
        return "images/window/equipment/currently_equipped.png"
    if mode == "links":
        return "images/window/scouter/links_applied.png"
    if mode.startswith("hexa"):
        return "images/window/scouter/hexa_title.png"
    return "images/window/scouter/character.png"


def scan_point(point, scale):
    if point is None:
        return None
    sx, sy = scale if isinstance(scale, tuple) else (scale, scale)
    return int(point[0] / sx), int(point[1] / sy)
