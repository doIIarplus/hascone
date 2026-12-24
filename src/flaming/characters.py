"""Independent character registry. Stores scanner profiles locally."""

import io
import json
import os
import re
import tempfile
import threading
import unicodedata
import uuid
from pathlib import Path
from urllib.parse import urlparse

import requests
from PIL import Image

PROFILE_DIR = Path("configs/characters")
lock = threading.RLock()


def checked(identifier):
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Invalid character identifier")
    return identifier


def portrait_path(identifier):
    return PROFILE_DIR / (checked(identifier) + ".png")


def load(identifier):
    path = PROFILE_DIR / (checked(identifier) + ".json")
    if not path.exists():
        raise ValueError("Choose an existing character")
    data = json.loads(path.read_text(encoding="utf8"))
    # Unified hover scans predate the legacy flame status field.
    for item in data.get("equipment", {}).values():
        if item.get("hover_scanned") and "stats" in item and item.get("flameable") is not False:
            item.setdefault("status", "scanned")
    return data


def write(data):
    checked(data["id"])
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=PROFILE_DIR, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, PROFILE_DIR / (data["id"] + ".json"))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


ORDER_PATH = Path("configs/character_order.json")


def _saved_order():
    try:
        order = json.loads(ORDER_PATH.read_text(encoding="utf8"))
        return [i for i in order if isinstance(i, str)] if isinstance(order, list) else []
    except (OSError, ValueError):
        return []


def listing():
    """Profiles in the user's saved order; new characters follow, oldest file name first."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    ids = [p.stem for p in sorted(PROFILE_DIR.glob("*.json"))]
    rank = {identifier: i for i, identifier in enumerate(_saved_order())}
    ids.sort(key=lambda identifier: rank.get(identifier, len(rank)))
    return [load(identifier) for identifier in ids]


def save_order(order):
    ids = {p.stem for p in PROFILE_DIR.glob("*.json")}
    if not isinstance(order, list) or len(set(order)) != len(order) or set(order) != ids:
        raise ValueError("The character order must list every saved character once.")
    ORDER_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=ORDER_PATH.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(order, f)
        os.replace(temporary, ORDER_PATH)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _clean_name(name):
    name = unicodedata.normalize("NFC", str(name).strip())
    if not 2 <= len(name) <= 16 or not name.isalnum():
        raise ValueError("Enter a MapleStory character name (2–16 letters or numbers)")
    return name


def _existing(name):
    return next((p for p in listing() if unicodedata.normalize("NFC", p["name"]).casefold() == name.casefold()), None)


def class_choices():
    """Classes every tool supports: Flame Score definitions that MapleScouter also maps."""
    from flaming.profiles import classes
    from scouter.profiles import class_info

    choices = []
    for key in classes():
        try:
            choices.append({"key": key, "label": class_info(key)["name"]})
        except ValueError:
            continue
    return sorted(choices, key=lambda c: c["label"].casefold())


def add_custom(name, job, level, world_id):
    """Track a character Nexon's rankings don't list. No Nexon lookups are made for it."""
    from bossing.tracker import WORLDS

    name = _clean_name(name)
    if not isinstance(job, str) or job not in {c["key"] for c in class_choices()}:
        raise ValueError("Choose a supported class")
    if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 300:
        raise ValueError("Character level must be 1–300")
    if isinstance(world_id, bool) or world_id not in WORLDS:
        raise ValueError("Choose the character's world")
    with lock:
        old = _existing(name)
        if old:
            return old
        data = {
            "id": uuid.uuid4().hex,
            "name": name,
            "class": job,
            "level": level,
            "world_id": world_id,
            "equipment": {},
            "version": 1,
            "custom": True,
        }
        write(data)
    return data


def set_level(identifier, level):
    """Save a level read or entered in Scouter, which is fresher than the weekly ranking."""
    with lock:
        data = load(identifier)
        if data.get("level") != level:
            data["level"] = level
            write({**data, "id": identifier})
    return data


def add(name):
    from flaming.profiles import classes
    from scouter.profiles import class_info

    name = _clean_name(name)
    row = _ranking(name)

    def key(v):
        return re.sub("[^a-z0-9]", "", v.casefold())

    api_job = row["jobName"]
    job_key = key(api_job)
    aliases = {
        "archmagefp": "FirePoison",
        "archmageil": "IceLightning",
        "archmagefirepoison": "FirePoison",
        "archmageicelightning": "IceLightning",
        "cannonmaster": "Cannoneer",
        "blademaster": "DualBlade",
    }
    info = class_info(aliases.get(job_key, api_job))
    job = next((c for c in classes() if key(c) == key(info["name"])), None)
    if job not in classes():
        raise ValueError("This class is not yet supported: " + row["jobName"])
    with lock:
        old = _existing(name)
        if old:
            return old
        data = {
            "id": uuid.uuid4().hex,
            "name": row["characterName"],
            "class": job,
            "level": row.get("level"),
            "world_id": row.get("worldID"),
            "equipment": {},
            "version": 1,
        }
        write(data)
    try:
        _save_portrait(row.get("characterImgURL", ""), data["id"])
    except (requests.RequestException, OSError, ValueError):
        pass  # The profile remains usable if the public avatar CDN is unavailable.
    return data


def _ranking(name):
    """The one public ranking row for this exact character name.

    The weekly board can leave out characters the all-time board lists (seen with new Lethes),
    so the all-time board is asked when the weekly one has no match."""
    for board in ("weekly", "legendary"):
        response = requests.get(
            "https://www.nexon.com/api/maplestory/ranking/v1/no-auth/na/overall",
            params={"id": board, "character_name": name},
            timeout=(10, 20),
        )
        response.raise_for_status()
        rows = [
            r for r in response.json().get("ranks", [])
            if unicodedata.normalize("NFC", r.get("characterName", "")).casefold() == name.casefold()
        ]
        if rows:
            break
    if len(rows) != 1:
        raise ValueError(
            "Nexon did not return one exact character. Check the spelling and ranking availability."
        )
    return rows[0]


def _save_portrait(url, identifier):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not re.fullmatch(r"msavatar\d+\.nexon\.net", parsed.hostname or ""):
        raise ValueError("Nexon did not provide a character image")
    image = requests.get(url, timeout=(10, 20), allow_redirects=False)
    image.raise_for_status()
    if len(image.content) > 5_000_000:
        raise ValueError("Portrait too large")
    Image.open(io.BytesIO(image.content)).convert("RGBA").save(portrait_path(identifier))


def lookup_world(identifier):
    """Save the character's Nexon world ID, looked up once for older profiles."""
    profile = load(identifier)
    if profile.get("custom"):
        return profile  # Custom characters aren't ranked; their world was chosen when added.
    name = profile["name"]
    try:
        world = _ranking(unicodedata.normalize("NFC", name)).get("worldID")
    except (requests.RequestException, ValueError):
        world = None  # The Bossing page lets the player choose the world instead.
    with lock:
        data = load(identifier)
        data["world_id"] = world if isinstance(world, int) else None
        write(data)
    return data


def refresh(identifier):
    """Fetch the character's current sprite and level from Nexon's public rankings."""
    profile = load(identifier)
    if profile.get("custom"):
        raise ValueError("Custom characters aren't in Nexon's rankings, so there is no image to refresh.")
    name = profile["name"]
    try:
        row = _ranking(unicodedata.normalize("NFC", name))
        _save_portrait(row.get("characterImgURL", ""), identifier)
    except (requests.RequestException, OSError) as exc:
        raise ValueError("Could not get the character image from Nexon. Try again later.") from exc
    with lock:
        data = load(identifier)
        # The ranking updates weekly; a higher level read or entered in Scouter is newer.
        if isinstance(row.get("level"), int) and row["level"] > (data.get("level") if isinstance(data.get("level"), int) else 0):
            data["level"] = row["level"]
        if isinstance(row.get("worldID"), int):
            data["world_id"] = row["worldID"]
        write(data)
    return data
