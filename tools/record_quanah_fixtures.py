"""Record OCR readings for the Quanah tooltip fixtures in tests/fixtures/quanah.

Run after adding a screenshot there: every crop the reader asks about (including
verification retries) is read once with the real model and saved to
readings.json, so tests replay them without PaddleOCR.

Also records tests/fixtures/resolution_1080_default: 1920 x 1080 Default Ratio
window captures (title bar and 1 px border included, as Snipping Tool saves
them), read after the same normalization a live scan applies.

    .venv/Scripts/python tools/record_quanah_fixtures.py
"""

import hashlib
import json
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from flaming.vision import PaddleRecognizer  # noqa: E402
from game_resolution import normalize_scan  # noqa: E402
from quanah.vision import read_piece  # noqa: E402

FIXTURES = ROOT / "tests/fixtures/quanah"
STRETCHED = ROOT / "tests/fixtures/resolution_1080_default"


def client(path):
    """The 1920 x 1080 game client inside a saved window capture."""
    return cv2.imread(str(path))[31:1111, 1:1921]


def key(crop):
    return str(crop.shape) + hashlib.sha256(crop.tobytes()).hexdigest()


def record_all(reader, folder, frames):
    readings = {}

    def record(crops, use_cache=True):
        rows = reader(crops, use_cache=use_cache)
        for crop, row in zip(crops, rows, strict=True):
            readings[key(crop)] = [row[0], float(row[1])]
        return rows

    for name, image in frames:
        try:
            print(name, read_piece(image, record))
        except Exception as exc:  # noqa: BLE001 - report every fixture
            print(name, "ERROR", exc)
    (folder / "readings.json").write_text(json.dumps(readings, indent=0, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    reader = PaddleRecognizer(str(ROOT / "models/PP-OCRv6_medium_rec"))
    record_all(reader, FIXTURES, [(p.name, cv2.imread(str(p))) for p in sorted(FIXTURES.glob("*.png"))])
    stretched = [p for p in sorted(STRETCHED.glob("*.png")) if not p.name.startswith(("ideal_", "filtered_equipment", "filtered_stats"))]
    record_all(reader, STRETCHED, [(p.name, normalize_scan(client(p), "quanah")[0]) for p in stretched])
