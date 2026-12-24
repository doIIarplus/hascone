import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from scouter.link_scan import LINKS, read_links

FIXTURES = Path(__file__).parent / "fixtures/links"
RECORDS = json.loads((FIXTURES / "readings.json").read_text(encoding="utf-8"))
APPLIED = [
    ("Elementalism", 3), ("Fury Unleashed", 3), ("Guiding Stars", 6), ("Hybrid Logic", 3),
    ("Judgment", 3), ("Moonlit Blade Learnings", 3), ("Qi Cultivation", 3), ("Solus", 3),
    ("Terms and Conditions", 3), ("Thief's Cunning", 9), ("Unfair Advantage", 3), ("Wild Rage", 3),
]


def frame():
    """The Link Manager's own and applied panels, where a 1080p Ideal Ratio client showed them."""
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    fixture = cv2.imread(str(FIXTURES / "bishop.png"))
    image[280:280 + fixture.shape[0], 475:475 + fixture.shape[1]] = fixture
    return image


def key(crop):
    return str(crop.shape) + hashlib.sha256(crop.tobytes()).hexdigest()


def replay(crops, **kwargs):
    return [tuple(RECORDS[key(c)]) for c in crops]


def test_truncated_own_link_just_under_auto_confidence_is_confirmed():
    # The real reading that failed: "Empirical Knowl.." at 96.64%.
    image = frame()
    text, confidence = replay([image[355:377, 537:648]])[0]
    assert text == "Empirical Knowl.." and .90 < confidence < .97

    result = read_links(image, replay)
    assert result["errors"] == []
    assert [(r["name"], r["level"]) for r in result["links"]] == [("Empirical Knowledge", 9), *APPLIED]
    assert [r["own"] for r in result["links"]] == [True] + [False] * 12
    assert result["values"]["linkSkill.magician"]["value"] == "9"
    # Agreement does not inflate the reported confidence.
    assert result["values"]["linkSkill.magician"]["confidence"] < .97
    assert result["values"]["linkSkill.kaiser"]["value"] == "0"


@pytest.mark.parametrize("slot", [0, 5])
@pytest.mark.parametrize("first,retry", [
    (("Empirical Knowl..", .966), ("Time to Prepare", .96)),  # Another link
    (("Empirical Knowl..", .966), ("Time to Prepare", .999)),
    (("Empirical Knowl..", .966), ("Empirical Knowl..", .89)),  # Too unsure to agree
    (("Empirical Knowl..", .89), ("Empirical Knowl..", .96)),
    (("Empirical Knowl..", .966), ("Emp", .999)),  # Not a link name
])
def test_uncertain_name_without_agreement_stays_unread(slot, first, retry):
    calls = []

    def reader(crops, **kwargs):
        calls.append(kwargs)
        readings = replay(crops) if len(crops) > 1 else [retry if kwargs else first]
        if len(crops) > 1:
            readings[0] = ("Empirical Knowl..", .99)  # Only the chosen slot is uncertain.
            readings[slot * 2] = first
        return readings

    result = read_links(frame(), reader)
    assert result["errors"] == [f"Could not confidently read equipped link slot {slot + 1}"]
    assert {"use_cache": False} in calls
    # An incomplete scan never zeroes the links it did not see.
    assert not any(v["value"] == "0" for v in result["values"].values())
    assert set(result["values"]) < {f"linkSkill.{k}" for k in LINKS.values()}
