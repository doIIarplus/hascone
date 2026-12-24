"""Hascone: MapleStory equipment scanning and Scouter."""

import contextlib
import copy
import io
import os
import secrets
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from stat import FILE_ATTRIBUTE_READONLY, S_IWRITE

ROOT = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("HASCONE_DATA_DIR", str(ROOT))).resolve()
DATA_ROOT.mkdir(parents=True, exist_ok=True)
os.chdir(DATA_ROOT)
SERVER_PORT = int(os.environ.get("HASCONE_PORT", "5001"))
sys.path.insert(0, str(ROOT / "src"))

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from flaming import characters
from scouter import profiles, service
from utils.payload_data import read_payload_json

app = Flask(__name__, static_folder="web", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
TOKEN = secrets.token_urlsafe(32)
scan_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scanner")
job_lock = threading.RLock()
job = {"active": False, "status": "idle"}
preview = None
generation = 0
LAYOUT = read_payload_json("src/flaming_data/equipment_layout.json")


@app.before_request
def local_only():
    if request.host not in (f"127.0.0.1:{SERVER_PORT}", f"localhost:{SERVER_PORT}"):
        return jsonify(error="Invalid local host"), 403
    if request.path.startswith("/api/scouter/browser/"):
        from scouter import browser

        if not browser.authorized(request.headers.get("X-Hascone-Browser-Token")):
            return jsonify(error="Retry to reconnect the MapleScouter verification window."), 403
        if request.path != "/api/scouter/browser/connect" and not browser.connected(request.headers.get("X-Hascone-Browser-Client")):
            return jsonify(error="Retry to reconnect the MapleScouter verification window."), 403
        return None
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-Hascone-Token") != TOKEN:
        return jsonify(error="Refresh the app to reconnect"), 403


@app.errorhandler(Exception)
def error(exc):
    if isinstance(exc, HTTPException):
        return jsonify(error=exc.description), exc.code
    if isinstance(exc, profiles.RevisionConflict):
        return jsonify(error=str(exc)), 409
    app.logger.info("%s: %s", type(exc).__name__, exc)
    return jsonify(error=str(exc)), 400


@app.get("/")
def index():
    return send_from_directory(ROOT / "web", "index.html")


@app.get("/api/session")
def session():
    return jsonify(token=TOKEN)


@app.get("/api/characters/<identifier>/scouter-preset")
def scouter_preset(identifier):
    from scouter.preset import export
    response=jsonify(export(identifier))
    response.headers['Cache-Control']='no-store'
    return response


@app.route("/api/ui/sections", methods=["GET", "POST"])
def section_preferences():
    import ui_preferences
    if request.method == "GET":
        return jsonify(ui_preferences.read())
    body=request.get_json() or {}
    return jsonify(ui_preferences.update(body.get("key"),body.get("collapsed")))


@app.get("/api/health")
def health():
    return jsonify(application="hascone", version="1.3.5")


@app.route("/api/characters", methods=["GET", "POST"])
def registry():
    if request.method == "POST":
        return jsonify(characters.add(request.json.get("name", "")))
    rows = characters.listing()
    return jsonify(profiles=rows, default_character=rows[0]["id"] if rows else None, layout=LAYOUT)


@app.post("/api/characters/custom")
def custom_character():
    body = request.get_json(silent=True) or {}
    return jsonify(characters.add_custom(body.get("name", ""), body.get("class"), body.get("level"), body.get("world_id")))


@app.get("/api/classes")
def class_list():
    return jsonify(classes=characters.class_choices())


@app.get("/api/worlds")
def world_list():
    from bossing import tracker

    return jsonify(worlds=[{"id": i, "name": n, "heroic": n in tracker.HEROIC} for i, n in tracker.WORLDS.items()])


@app.post("/api/characters/order")
def character_order():
    with characters.lock:
        characters.save_order((request.get_json(silent=True) or {}).get("order"))
    return jsonify(order=[row["id"] for row in characters.listing()])


@app.get("/api/characters/<identifier>/portrait")
def portrait(identifier):
    path = characters.portrait_path(identifier)
    if not path.exists():
        return send_from_directory(ROOT / "web", "avatar.svg")
    return send_from_directory(path.parent.resolve(), path.name)


@app.post("/api/characters/<identifier>/portrait")
def refresh_portrait(identifier):
    data = characters.refresh(identifier)
    return jsonify(level=data.get("level"))


def _clear_readonly(function, path, error):
    # Windows refuses to remove read-only files and folders, e.g. ones restored from a backup.
    # Anything else, such as a file another program holds open, still fails.
    if function not in (os.unlink, os.rmdir) or not getattr(os.lstat(path), "st_file_attributes", 0) & FILE_ATTRIBUTE_READONLY:
        raise error
    os.chmod(path, os.lstat(path).st_mode | S_IWRITE)
    function(path)


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onexc=_clear_readonly)
        return
    try:
        os.unlink(path)
    except PermissionError as error:
        _clear_readonly(os.unlink, path, error)


# Written into a trash folder before anything moves into it, and removed only once its delete is done (or undone).
# A folder that still has it holds files of a character that still exists, or of a delete that stopped partway.
KEEP_MARKER = "NOT-DELETED.txt"


def _empty_trash(trash):
    """Best effort: a deleted character's files that could not be removed last time. Folders marked with
    KEEP_MARKER are never removed: their delete did not finish, so their files may still be needed."""
    for leftover in trash.iterdir() if trash.is_dir() else ():
        if (leftover / KEEP_MARKER).exists():
            continue
        try:
            _remove(leftover)
        except OSError as error:
            app.logger.info("Could not remove %s: %s", leftover, error)


def _unmark(aside, remove=False):
    """Clear a trash folder's KEEP_MARKER (and with `remove`, the empty folder). If that fails, the folder is only
    kept, never lost."""
    try:
        (aside / KEEP_MARKER).unlink(missing_ok=True)
        if remove:
            aside.rmdir()
    except OSError as error:
        app.logger.info("Could not clear %s: %s", aside, error)


@app.delete("/api/characters/<identifier>")
def delete_character(identifier):
    import hover_queue

    with job_lock, service._lock, characters.lock, profiles.lock:
        characters.load(identifier)
        if job.get("active") or hover_queue.status(identifier)["pending"]:
            return jsonify(error="Wait for scanning and processing to finish before deleting this character."), 409
        calculation = service.state()
        if calculation.get("active") and calculation.get("profile") == identifier:
            return jsonify(error="Wait for this character's Scouter calculation to finish before deleting it."), 409
        folder = characters.PROFILE_DIR / identifier
        parent = characters.PROFILE_DIR.resolve()
        if folder.is_symlink() or folder.resolve() != parent / identifier:
            raise ValueError("Invalid character data folder")
        trash = characters.PROFILE_DIR.parent / ".deleted"
        _empty_trash(trash)
        # Move everything aside first, so a file that cannot be moved leaves the character whole.
        aside = trash / f"{identifier}-{secrets.token_hex(4)}"
        aside.mkdir(parents=True)
        # Marked first, so that whatever fails below, the trash is never emptied of this character's files.
        try:
            (aside / KEEP_MARKER).write_text("A delete of this character is in progress, or stopped partway.\n",
                                             encoding="utf-8")
        except OSError as error:
            with contextlib.suppress(OSError):
                aside.rmdir()
            app.logger.info("Could not start deleting %s: %s", identifier, error)
            return jsonify(error=f"Could not start deleting this character. Nothing was changed. ({error})"), 409
        moved = []
        try:
            for name, path in (
                ("scans", folder),
                ("character.json", characters.PROFILE_DIR / f"{identifier}.json"),
                ("scouter.json", profiles.DIRECTORY / f"{identifier}.json"),
                ("portrait.png", characters.portrait_path(identifier)),
            ):
                if os.path.lexists(path):
                    os.replace(path, aside / name)
                    moved.append((path, aside / name))
        except OSError as error:
            app.logger.info("Could not delete %s: %s", identifier, error)
            # Put back every file that can be, even if one cannot.
            stuck = []
            for path, target in reversed(moved):
                try:
                    os.replace(target, path)
                except OSError as restore_error:
                    stuck.append((path, target))
                    app.logger.warning("Could not restore %s to %s: %s", target, path, restore_error)
            if not stuck:
                _unmark(aside, remove=True)
                return jsonify(error=f"Close any program using this character's files, then try again. ({error})"), 409
            # The marker stays, so the trash is never emptied of them; say where each file belongs if possible.
            with contextlib.suppress(OSError):
                (aside / KEEP_MARKER).write_text(
                    "A delete of this character failed and these files could not be moved back.\n"
                    + "".join(f"{target.name} belongs at {path}\n" for path, target in stuck), encoding="utf-8")
            return jsonify(error=f"Some of this character's files could not be moved back. Close any program using "
                                 f"them, then move them from {aside} to where {aside / KEEP_MARKER} says. ({error})"), 409
        # Everything is aside: the delete is done, so these files may go with the trash.
        _unmark(aside)
        characters.save_order([row["id"] for row in characters.listing()])
        hover_queue.reset(identifier)
        _empty_trash(trash)
    from bossing import tracker

    tracker.forget(identifier)
    return jsonify(deleted=identifier)


def _bossing():
    from bossing import tracker

    roster = characters.listing()
    missing = [p["id"] for p in roster if "world_id" not in p]
    if missing:
        # Profiles saved before world tracking ask Nexon once; failures fall back to a manual choice.
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(characters.lookup_world, missing))
        roster = characters.listing()
    return tracker.summary(roster)


@app.get("/api/bossing")
def bossing():
    return jsonify(_bossing())


@app.put("/api/bossing/characters/<identifier>")
def bossing_configure(identifier):
    from bossing import tracker

    characters.load(identifier)
    body = request.get_json(silent=True) or {}
    tracker.configure(identifier, **{key: body[key] for key in ("world", "bosses", "remove_clears") if key in body})
    return jsonify(_bossing())


@app.put("/api/bossing/characters/<identifier>/clears")
def bossing_clear(identifier):
    from bossing import tracker

    body = request.get_json(silent=True) or {}
    tracker.set_clear(identifier, body.get("boss"), body.get("count"), characters.load(identifier))
    return jsonify(_bossing())


@app.post("/api/bossing/drops")
def bossing_add_drop():
    from bossing import tracker

    tracker.add_drop(request.get_json(silent=True) or {}, {p["id"] for p in characters.listing()})
    return jsonify(_bossing())


@app.put("/api/bossing/drops/<identifier>")
def bossing_update_drop(identifier):
    from bossing import tracker

    tracker.update_drop(identifier, request.get_json(silent=True) or {}, {p["id"] for p in characters.listing()})
    return jsonify(_bossing())


@app.delete("/api/bossing/drops/<identifier>")
def bossing_delete_drop(identifier):
    from bossing import tracker

    tracker.delete_drop(identifier)
    return jsonify(_bossing())


# Quanah: the seasonal event-equipment set solver. One global list, no character.
QUANAH_QUEUE = "quanah"


@app.get("/api/quanah")
def quanah():
    from quanah import store

    return jsonify(store.payload())


@app.put("/api/quanah/settings")
def quanah_settings():
    from quanah import store

    body = request.get_json(silent=True) or {}
    store.configure(class_key=body.get("class"), build=body.get("build"))
    return jsonify(store.payload())


@app.post("/api/quanah/items")
def quanah_add_item():
    from quanah import store

    body = request.get_json(silent=True) or {}
    store.add_item(body.get("slot"), body.get("lines"), item_class=body.get("item_class"))
    return jsonify(store.payload())


@app.put("/api/quanah/items/<identifier>")
def quanah_update_item(identifier):
    from quanah import store

    body = request.get_json(silent=True) or {}
    store.update_item(identifier, body.get("slot"), body.get("lines"), body.get("item_class"))
    return jsonify(store.payload())


# FLAG is one of quanah.store.MARKS; anything else is refused there.
@app.put("/api/quanah/items/<identifier>/<flag>")
def quanah_mark_item(identifier, flag):
    from quanah import store

    body = request.get_json(silent=True) or {}
    store.mark_item(identifier, flag, body.get(flag))
    return jsonify(store.payload())


@app.delete("/api/quanah/items/<identifier>")
def quanah_delete_item(identifier):
    from quanah import store

    store.delete_item(identifier)
    return jsonify(store.payload())


@app.delete("/api/quanah/items")
def quanah_clear_items():
    from quanah import store

    store.clear_items()
    return jsonify(store.payload())


# Dimensional missions: checkmarks whose completion cascades along each chain.
@app.get("/api/quanah/missions")
def quanah_missions():
    from quanah import missions

    return jsonify(missions.payload())


@app.put("/api/quanah/missions/<identifier>")
def quanah_set_mission(identifier):
    from quanah import missions

    body = request.get_json(silent=True) or {}
    return jsonify(missions.set_done(identifier, body.get("done"), body.get("cascade", True)))


@app.delete("/api/quanah/missions/round")
def quanah_reset_round_missions():
    from quanah import missions

    return jsonify(missions.reset_round())


@app.post("/api/quanah/scan")
def quanah_scan():
    """Watch the game and capture every event item hovered, until /api/scan/cancel."""
    global generation, preview, job
    import hover_queue
    import ocr_worker
    from quanah import store

    body = request.get_json(silent=True) or {}
    if not store.read()["class"]:
        raise ValueError("Choose your class first")
    if not isinstance(body.get("window"), int) or isinstance(body.get("window"), bool):
        raise ValueError("Choose the game window")
    with job_lock:
        if job.get("active"):
            raise ValueError("A capture is already running")
        generation += 1
        token = generation
        preview = None
        hover_queue.reset(QUANAH_QUEUE)
        job = {"active": True, "status": "watching", "mode": "quanah", "captured": 0,
               "message": "Hover an event item in your inventory or Equipment."}
        scan_executor.submit(_quanah_perform, {"mode": "quanah", "window": body["window"]}, token)
        state = dict(job)
    ocr_worker.warm()
    return jsonify(state)


def _quanah_perform(body, token):
    global job
    import scan_worker

    try:
        with scan_worker.session():
            _quanah_watch(body, token)
    except Exception as exc:
        with job_lock:
            if token == generation and job.get("active"):
                job = {"active": False, "status": "error", "message": str(exc)}
        raise


QUANAH_FAILED = Path("logs/quanah-failed")


def _keep_failed_capture(frame):
    """Save a capture that could not be read, keeping the 20 newest, so it can be diagnosed."""
    from utils.image_files import encode_png

    QUANAH_FAILED.mkdir(parents=True, exist_ok=True)
    path = QUANAH_FAILED / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000_000:09d}.png"
    path.write_bytes(encode_png(frame))
    for old in sorted(QUANAH_FAILED.glob("*.png"))[:-20]:
        old.unlink(missing_ok=True)
    return path


def _save_quanah_piece(frame, anchor):
    from ocr_worker import read
    from quanah import store
    from quanah.lines import SKIPPED

    try:
        piece = read(frame, "quanah:%d:%d" % anchor)
    except Exception as exc:
        # Another item (a shoulder, a medal) is expected, not a failure worth keeping.
        if not str(exc).startswith(SKIPPED):
            try:
                _keep_failed_capture(frame)
            except Exception:
                pass  # The reading failed either way; only the copy for diagnosis is lost.
        raise
    store.add_item(piece["slot"], piece["lines"], raw=piece["raw"], name=piece["name"],
                   item_class=piece["item_class"], source="scan")


def _quanah_watch(body, token):
    global job
    import hover_queue
    import scan_worker

    previous, captured = None, 0

    def update(message):
        global job
        with job_lock:
            if token != generation:
                return False
            job = {"active": True, "status": "watching", "mode": "quanah", "captured": captured, "message": message}
            return True

    while True:
        with job_lock:
            if token != generation:
                return
        try:
            frame, mark, anchor = scan_worker.call("quanah_step", body, previous)
        except (ImportError, AttributeError, TypeError) as exc:
            with job_lock:
                if token == generation:
                    job = {"active": False, "status": "error", "fatal": True, "message": str(exc)}
            return
        except Exception as exc:
            if not update(str(exc)):
                return
            time.sleep(0.12)
            continue
        if frame is None:
            # Nothing hovered: the same item may be captured again next time.
            previous = None
            if not update("Captured " + str(captured) + ". Hover the next item." if captured
                          else "Hover an event item in your inventory or Equipment."):
                return
            time.sleep(0.12)
            continue
        previous = mark
        captured += 1
        with job_lock:
            if token != generation:
                return
            hover_queue.submit_task(QUANAH_QUEUE, f"piece-{token}-{captured}",
                                    lambda frame=frame, anchor=anchor: _save_quanah_piece(frame, anchor))
        if not update(f"Captured {captured}. Reading in the background; hover the next item."):
            return
        time.sleep(0.12)


@app.get("/api/characters/<identifier>/equipment/<slot>/icon")
def icon(identifier, slot):
    characters.load(identifier)
    if slot not in LAYOUT["slots"]:
        raise ValueError("Unknown equipment slot")
    folder = (characters.PROFILE_DIR / identifier).resolve()
    if not (folder / (slot + ".png")).is_file():
        response = send_from_directory(ROOT / "web", "item-placeholder.svg")
        response.headers["Cache-Control"] = "no-store"
        return response
    return send_from_directory(folder, slot + ".png", max_age=0)


@app.get("/api/characters/<identifier>")
def character(identifier):
    from cubing.item_database import item_metadata
    from cubing.scoring import current_score
    from flaming.character_score import scoring
    from flaming.score import flame_score
    from flaming.stats import Stat

    data = characters.load(identifier)
    score, data["flame_scoring"] = scoring(data)
    from cubing.character_score import scoring as potential_scoring
    cube_score, attack_score, data["potential_scoring"] = potential_scoring(data)
    for slot, item in data["equipment"].items():
        if "stats" in item:
            item["flame_score"] = round(
                float(flame_score([Stat(**s) for s in item["stats"]], score)), 1
            )
        if item.get("potential"):
            item["equivalent"] = current_score(
                slot,
                data["class"],
                item["potential"],
                score=cube_score, attack_score=attack_score,
                item_level=(item_metadata(slot, item) or {}).get("level"),
            )
    return jsonify(data)


@app.get("/api/characters/<identifier>/equipment/<slot>/flame-tiers")
def flame_tiers(identifier, slot):
    from flaming.breakdown import breakdown
    if slot not in LAYOUT["slots"]:
        raise ValueError("Unknown equipment slot")
    return jsonify(breakdown(characters.load(identifier)["equipment"].get(slot, {}), slot))


@app.post("/api/characters/<identifier>/equipment/<slot>/flame")
def edit_flame(identifier, slot):
    from flaming.stats import PERCENT_STATS, STAT_NAMES
    if slot not in LAYOUT["slots"]:
        raise ValueError("Unknown equipment slot")
    body = request.get_json() or {}
    values = body.get("values")
    if not isinstance(values, dict) or set(values) - set(STAT_NAMES.values()):
        raise ValueError("Choose valid flame stats")
    stats = []
    for name, value in values.items():
        if type(value) is not int or value < 0 or value > 999999:
            raise ValueError("Flame values must be nonnegative whole numbers")
        if name in PERCENT_STATS and value > 100:
            raise ValueError("Flame percentages cannot exceed 100")
        if value:
            stats.append({"name": name, "value": -value if name == "Reduced level requirement" else value, "percent": name in PERCENT_STATS})
    with characters.lock:
        data = characters.load(identifier)
        item = data["equipment"].get(slot)
        if not item or not item.get("name"):
            raise ValueError("Scan this item before editing its flame")
        if body.get("item") != item["name"] or body.get("updated") != item.get("updated"):
            raise ValueError("This item changed. Reopen the editor and try again.")
        if item.get("flameable", LAYOUT["slots"][slot].get("flameable", True)) is False:
            raise ValueError("This item cannot have flames")
        item.update(stats=stats, status="scanned", updated=profiles.now())
        characters.write(data)
    return character(identifier)


@app.post("/api/characters/<identifier>/equipment/<slot>/starforce-modes")
def item_starforce_modes(identifier, slot):
    """Fix this item's Star Force enhancement modes, or clear them to optimize per star."""
    from starforce.cost import item_modes

    modes = item_modes((request.get_json(silent=True) or {}).get("modes"))
    return _set_item_setting(identifier, slot, "starforce_modes", modes)


@app.post("/api/characters/<identifier>/equipment/<slot>/starforce-target")
def item_starforce_target(identifier, slot):
    """Rank every star up to this item's target, or clear it to rank only the next star.

    A target above the item's star limit is kept as typed; ranking stops at the limit."""
    from starforce.cost import item_target

    target = item_target((request.get_json(silent=True) or {}).get("target"))
    return _set_item_setting(identifier, slot, "starforce_target", target)


def _set_item_setting(identifier, slot, key, value):
    """Save a player setting on this slot's scanned item, or clear it when VALUE is empty."""
    with characters.lock:
        data = characters.load(identifier)
        item = data["equipment"].get(slot)
        if slot not in LAYOUT["slots"] or not isinstance(item, dict):
            raise ValueError("Scan this item first")
        if value:
            item[key] = value
        else:
            item.pop(key, None)
        characters.write(data)
    return character(identifier)


@app.post("/api/characters/<identifier>/equipment/<slot>/skip-upgrades")
def item_skip_upgrades(identifier, slot):
    """Leave flame, cube or starforce upgrades for this slot out of the recommendations."""
    from upgrade_skips import normalize

    skip = normalize((request.get_json(silent=True) or {}).get("skip"))
    with characters.lock:
        data = characters.load(identifier)
        item = data["equipment"].get(slot)
        if slot not in LAYOUT["slots"] or not isinstance(item, dict):
            raise ValueError("Scan this item first")
        if skip:
            item["skip_upgrades"] = skip
        else:
            item.pop("skip_upgrades", None)
        characters.write(data)
    return character(identifier)


@app.post("/api/characters/<identifier>/scoring")
def character_scoring(identifier):
    from flaming.character_score import scoring
    from flaming.score import normalize_score

    body = request.get_json(silent=True) or {}
    source = body.get("source")
    if source not in ("default", "scouter", "custom"):
        return jsonify(error="Choose default, Scouter or custom weights"), 400
    with characters.lock:
        data = characters.load(identifier)
        _, info = scoring(data)
        if source == "scouter" and info["scouter_weights"] is None:
            return jsonify(error="Calculate Scouter for this character first."), 400
        if source == "custom":
            # Start from the weights in effect; unlisted stats keep the class defaults.
            weights = body.get("weights") or data.get("flame_custom_weights") or info["weights"]
            data["flame_custom_weights"] = normalize_score({"class": data["class"], "weights": weights})["weights"]
        data["flame_weight_source"] = source
        data.pop("flame_all_stat_source", None)
        characters.write(data)
    return character(identifier)


@app.post("/api/characters/<identifier>/potential-scoring")
def potential_scoring_source(identifier):
    from cubing.character_score import scoring
    source = (request.get_json(silent=True) or {}).get("source")
    if source not in ("default", "scouter"):
        return jsonify(error="Choose default or Scouter weights"), 400
    with characters.lock:
        data = characters.load(identifier)
        _, _, info = scoring(data)
        if source == "scouter" and info["scouter_weights"] is None:
            return jsonify(error=info["reason"]), 400
        data["potential_weight_source"] = source
        characters.write(data)
    return character(identifier)


@app.get("/api/characters/<identifier>/gear-value")
def gear_value(identifier):
    from enhancement_analysis import gear_value

    return jsonify(gear_value(characters.load(identifier)))


def _warm_gear_values():
    """Price every character's gear after launch so the overview shows values right away."""
    from enhancement_analysis import gear_value

    for profile in characters.listing():
        try:
            gear_value(profile)
        except Exception as exc:  # A character that fails to price still loads on demand.
            app.logger.info("Gear value for %s: %s", profile["id"], exc)


@app.get("/api/characters/<identifier>/enhancement-analysis")
def enhancement_analysis(identifier):
    from enhancement_analysis import snapshot
    return jsonify(snapshot(characters.load(identifier)))


@app.route("/api/scouter/characters/<identifier>", methods=["GET", "POST"])
def scouter_profile(identifier):
    return jsonify(
        profiles.snapshot(identifier)
        if request.method == "GET"
        else profiles.save_inputs(identifier, request.json)
    )


@app.post("/api/scouter/characters/<identifier>/inputs/restore")
def restore_inputs(identifier):
    from scouter import input_versions

    return jsonify(input_versions.restore(identifier, request.json))


@app.post("/api/scouter/characters/<identifier>/calculate")
def calculate(identifier):
    return jsonify(service.start(identifier))


@app.post("/api/scouter/characters/<identifier>/simulate")
def simulate(identifier):
    return jsonify(service.start_simulation(identifier, request.json))


@app.delete("/api/scouter/characters/<identifier>/history/<record>/simulations/<run>")
def delete_simulation(identifier, record, run):
    service.delete_simulation(identifier, record, run)
    return jsonify(deleted=run)


@app.post("/api/scouter/characters/<identifier>/hexa-order")
def hexa_order(identifier):
    return jsonify(service.start_hexa_order(identifier, request.json))


@app.get("/api/scouter/characters/<identifier>/swap/catalog")
def swap_catalog(identifier):
    from itemswap.service import catalog_payload

    return jsonify(catalog_payload(identifier))


@app.post("/api/scouter/characters/<identifier>/swap/preview")
def swap_preview(identifier):
    from itemswap.service import preview

    return jsonify(preview(identifier, request.json))


@app.post("/api/scouter/characters/<identifier>/swap/rentals")
def swap_rentals(identifier):
    from itemswap.service import rentals_for

    request_body = request.json
    if not isinstance(request_body, dict) or not isinstance(request_body.get("config"), dict):
        raise ValueError("Send the item swap setup")
    return jsonify(rentals_for(request_body["config"]))


@app.post("/api/scouter/characters/<identifier>/swap/simulate")
def swap_simulate(identifier):
    return jsonify(service.start_swap_simulation(identifier, request.json))


@app.delete("/api/scouter/characters/<identifier>/history/<record>/swaps/<run>")
def delete_swap_run(identifier, record, run):
    service.delete_swap_run(identifier, record, run)
    return jsonify(deleted=run)


@app.get("/api/scouter/characters/<identifier>/hyper")
def hyper_payload(identifier):
    from hyperstats.service import payload

    return jsonify(payload(identifier))


@app.post("/api/scouter/characters/<identifier>/hyper/optimize")
def hyper_optimize(identifier):
    from hyperstats.service import optimize

    return jsonify(optimize(identifier, request.json))


@app.post("/api/scouter/characters/<identifier>/hyper/verify")
def hyper_verify(identifier):
    return jsonify(service.start_hyper_verification(identifier, request.json))


@app.delete("/api/scouter/characters/<identifier>/history/<record>/hyper/<run>")
def delete_hyper_run(identifier, record, run):
    service.delete_hyper_run(identifier, record, run)
    return jsonify(deleted=run)


@app.get("/api/scouter/characters/<identifier>/hexa-stat")
def hexa_stat_payload(identifier):
    from hexastat.service import payload

    return jsonify(payload(identifier))


@app.post("/api/scouter/characters/<identifier>/hexa-stat/optimize")
def hexa_stat_optimize(identifier):
    from hexastat.service import optimize

    return jsonify(optimize(identifier, request.json))


@app.post("/api/scouter/characters/<identifier>/hexa-stat/verify")
def hexa_stat_verify(identifier):
    return jsonify(service.start_hexa_stat_verification(identifier, request.json))


@app.delete("/api/scouter/characters/<identifier>/history/<record>/hexa-stat/<run>")
def delete_hexa_stat_run(identifier, record, run):
    service.delete_hexa_stat_run(identifier, record, run)
    return jsonify(deleted=run)


@app.post("/api/scouter/characters/<identifier>/suggestions")
def suggestions(identifier):
    return jsonify(service.start_suggestions(identifier))


@app.post("/api/scouter/characters/<identifier>/starforce-options")
def starforce_options(identifier):
    return jsonify(profiles.save_starforce_options(identifier, request.json))


@app.get("/api/scouter/characters/<identifier>/history/<record>")
def history(identifier, record):
    from scouter.boss_cuts import with_boss_cuts

    return jsonify(with_boss_cuts(next(r for r in profiles.load(identifier)["history"] if r["id"] == record)))


@app.post("/api/scouter/characters/<identifier>/history/<record>/name")
def name_snapshot(identifier, record):
    name = (request.get_json() or {}).get("name")
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise ValueError("Snapshot names must be text up to 80 characters")
    with profiles.lock:
        data = profiles.load(identifier)
        saved = next((row for row in data["history"] if row["id"] == record), None)
        if saved is None:
            raise ValueError("Snapshot not found")
        saved["name"] = name.strip()
        profiles.write(identifier, data)
    return jsonify(name=saved["name"])


@app.delete("/api/scouter/characters/<identifier>/history/<record>")
def delete_snapshot(identifier, record):
    service.delete_result(identifier, record)
    return jsonify(deleted=record)


@app.get("/api/scouter/icons/<name>")
def scouter_icon(name):
    return send_from_directory(ROOT / "src/scouter/data/icons", name)


@app.get("/api/scouter/settings")
def scouter_settings():
    from scouter import settings

    return jsonify(settings.read())


@app.post("/api/scouter/connect")
def scouter_connect():
    return jsonify(service.connect())


@app.get("/api/scouter/browser/jobs")
def scouter_browser_jobs():
    from scouter import browser

    job = browser.poll(timeout=20 if request.args.get("idle") == "1" else 1,
                       consumer=request.headers.get("X-Hascone-Browser-Client"))
    return jsonify(job=job, busy=service.state()["active"])


@app.post("/api/scouter/browser/connect")
def scouter_browser_connect():
    from scouter import browser

    browser.connect((request.get_json(silent=True) or {}).get("client"))
    return jsonify(connected=True)


@app.post("/api/scouter/browser/disconnect")
def scouter_browser_disconnect():
    from scouter import browser

    browser.disconnect()
    return jsonify(connected=False)


@app.post("/api/scouter/browser/jobs/<identifier>/progress")
def scouter_browser_progress(identifier):
    from scouter import browser

    body = request.get_json(silent=True) or {}
    return jsonify(active=browser.progress(identifier, body.get("verifying") is True,
                                          request.headers.get("X-Hascone-Browser-Client")))


@app.post("/api/scouter/browser/session")
def scouter_browser_session():
    from scouter import session

    session.install(request.get_json())
    return jsonify(ok=True)


@app.post("/api/scouter/browser/jobs/<identifier>/result")
def scouter_browser_result(identifier):
    from scouter import browser

    return jsonify(accepted=browser.complete(identifier, request.get_json(silent=True),
                                            request.headers.get("X-Hascone-Browser-Client")))


@app.post("/api/scouter/settings")
def scouter_settings_save():
    from scouter import settings

    return jsonify(settings.save((request.get_json(silent=True) or {}).get("cookie", "")))


@app.get("/api/scouter/state")
def calculation_state():
    return jsonify(service.state())


@app.post("/api/scouter/cancel")
def cancel_calculation():
    return jsonify(service.stop())


def _combat_power(user):
    """Combat Power read from Character Info during a Scouter scan, if any."""
    try:
        value = int(float(user["stat"].get("maple_combatPower") or 0))
    except (TypeError, ValueError):
        return None
    return value or None


@app.get("/api/summary")
def summary():
    from scouter.hexa_costs import fragments

    rows=[]
    for character in characters.listing():
        data=profiles.load(character["id"])
        user=profiles.effective(data)
        digest=profiles.fingerprint(user)
        # Only saved levels count; the form's placeholder defaults are not scans.
        spent,partial,minimum=fragments(data["inputs"],data["class_info"])
        latest=next(iter(reversed(data["history"])),None)
        current=next((r for r in reversed(data["history"]) if r.get("fingerprint")==digest),None)
        result=current or latest
        calculated=(result or {}).get("damage",{}).get("calculatedData",{})
        equipment=character.get("equipment",{})
        rows.append({"id":character["id"],"name":character["name"],"class":character["class"],"level":character.get("level"),"custom":bool(character.get("custom")),
            "hexa":calculated.get("boss380_hexaStat"),"result_created":(result or {}).get("created"),"stale":bool(result and not current),
            "scanned":sum(bool(item.get("hover_scanned")) for item in equipment.values()),"equipped":len(equipment),
            "stars":sum(item.get("starforce",{}).get("stars",0) for item in equipment.values() if item.get("starforce",{}).get("status")=="scanned"),
            "fragments":spent,"fragments_partial":partial,"fragments_minimum":minimum,
            "erda_link":bool(data["class_info"].get("shine")),"cp":_combat_power(user)})
    return jsonify(profiles=rows)


@app.post("/api/characters/<identifier>/progression")
def ensure_progression(identifier):
    return jsonify(service.ensure_suggestions(identifier))


@app.route("/api/potential-weights", methods=["GET", "POST"])
def potential_weights():
    from cubing import profiles as weights

    if request.method == "GET":
        return jsonify(weights.catalog())
    return jsonify(weights.save(request.json["settings"], request.json["revision"]))


@app.get("/api/windows")
def windows():
    import capture

    return jsonify(capture.windows())


def modes(identifier, *, recommended_only=True):
    info = profiles.load(identifier)["class_info"]
    result = [
        {
            "mode": "overview",
            "label": "Character stats",
            "instruction": "Open Character Info (L by default), expand Details, and keep the entire stats panel visible. Let temporary buffs settle.",
        }
    ]
    for role, stat in [("mainStat", info["main"]), ("subStat", info["sub"]), ("ssubStat", info.get("sub2"))]:
        if stat:
            result.append(
                {
                    "mode": "tooltip:" + role,
                    "label": stat + " breakdown",
                    "instruction": f"Hover anywhere on the {stat} row in Character Info. Keep the Base Value / % Value tooltip open until capture finishes.",
                }
            )
    result += [
        {
            "mode": "tooltip:atk",
            "label": "Attack breakdown",
            "instruction": "Hover anywhere on your "
            + ("Magic ATT" if info["main"] == "INT" else "Attack Power")
            + " row in Character Info. Keep its breakdown tooltip visible.",
        },
        {
            "mode": "weapon",
            "label": "Weapon attack",
            "instruction": "Open Equipment and hover your equipped weapon. Keep its full stat tooltip visible.",
        },
        {
            "mode": "links",
            "label": "Equipped link skills",
            "instruction": "Open Skills → Beginner → Link Manager. Show the equipped links at the top and move the cursor clear of their names and levels.",
        },
        {
            "mode": "hexa",
            "label": "HEXA levels",
            "instruction": "Open Skills → HEXA Matrix → HEXA Skills. Keep the full matrix visible; hover any unread nodes in the following steps.",
        },
    ]
    for key, core in info["cores"].items():
        if core.get("url") and key in profiles.HEXA_INPUTS:
            result.append(
                {
                    "mode": "hexa_hover:" + key,
                    "label": core.get("english_title") or key,
                    "instruction": "In HEXA Skills, hover "
                    + (core.get("english_title") or key)
                    + " and show its [Level] tooltip. Skip this if the matrix scan already read it.",
                }
            )
    result.append(
        {
            "mode": "hexa_hover:solJanus",
            "label": "Sol Janus",
            "instruction": "Hover Sol Janus in HEXA Skills so its [Level] tooltip is visible. Skip if already read.",
        }
    )
    if recommended_only and characters.load(identifier)["equipment"].get("weapon",{}).get("weapon_attack"):
        result = [step for step in result if step["mode"] != "weapon"]
    if info.get("shine"):
        result = [step for step in result if not step["mode"].startswith("hexa")]
        result += [{
            "mode": f"shine:{info['slug']}:{position}",
            "label": "Erda Link skills · " + position,
            "instruction": "Scroll the VI skill list all the way to the " + position
            + ". Open Skills → VI, move the cursor off the skill rows, and leave the full list visible. "
            + ("After capture, scroll to the bottom for the next step." if position == "top"
               else "If the whole list fits without scrolling, leave it as it is."),
        } for position in ("top", "bottom")]
    return result


@app.get("/api/characters/<identifier>/steps")
def steps(identifier):
    return jsonify(modes(identifier))


@app.get("/api/scan")
def scan_state():
    with job_lock:
        return jsonify(job)


@app.get("/api/scan/image")
def scan_image():
    from flask import send_file

    with job_lock:
        if preview is None:
            raise ValueError("No capture available")
        return send_file(io.BytesIO(preview["png"]), mimetype="image/png", max_age=0)


@app.get("/api/scan/queue/<identifier>")
def hover_queue_state(identifier):
    import hover_queue

    return jsonify(hover_queue.status(identifier))


@app.get("/api/scan/queues")
def scan_queues():
    import hover_queue
    return jsonify(hover_queue.all_status())


@app.post("/api/scan/queue/<identifier>/reset")
def hover_queue_reset(identifier):
    import hover_queue

    hover_queue.reset(identifier)
    return jsonify(hover_queue.status(identifier))


@app.post("/api/scan/cancel")
def cancel_scan():
    """Stop the current scan. With "release" (the guide closed), also close the scan processes."""
    global generation, preview, job
    import scan_worker

    with job_lock:
        generation += 1
        scan_worker.stop()
        preview = None
        job = {"active": False, "status": "cancelled", "message": "Capture discarded."}
        state = dict(job)
    if (request.get_json(silent=True) or {}).get("release"):
        _release_scan_processes()
    return jsonify(state)


def _release_scan_processes():
    """Close the scanner; close OCR too unless background reads still need it."""
    import hover_queue
    import ocr_worker
    import scan_worker

    scan_worker.release()
    if not any(state["pending"] for state in hover_queue.all_status().values()):
        ocr_worker.release()


@app.post("/api/scan")
def start_scan():
    global generation, preview, job
    body = request.json
    identifier, mode = body["character"], body["mode"]
    characters.load(identifier)
    import hover_queue
    pending = hover_queue.status(identifier)["pending"]
    if (mode == "equipment" and pending) or mode in pending or body.get("slot") in pending:
        raise ValueError("This character's captured readings are still processing. Scan another character meanwhile.")
    # Background OCR may finish after the guide loads. A completed step is
    # still supported even when a newly generated guide would omit it.
    if mode not in ["equipment", "hover:any"] + ["hover:"+slot for slot in LAYOUT["slots"]] + [s["mode"] for s in modes(identifier, recommended_only=False)]:
        raise ValueError("Unknown scan step")
    if mode.startswith("shine:") and (not isinstance(body.get("session"), str) or not 1 <= len(body["session"]) <= 128):
        raise ValueError("Start a guided SHINE scan to capture the top and bottom together.")
    slot = body.get("slot")
    if mode == "hover:any":
        if not body.get("watch") or not body.get("slots") or set(body["slots"]) - set(LAYOUT["slots"]):
            raise ValueError("Choose the equipment slots to scan")
    elif mode.startswith("hover:") and slot not in LAYOUT["slots"]:
        raise ValueError("Choose an equipment slot")
    delay = 0 if body.get("watch") else float(body.get("delay", 5))
    if not 0 <= delay <= 15:
        raise ValueError("Countdown must be between 0 and 15 seconds")
    # Bind the preview to the selected profile and its current revision.
    stamp = _preview_stamp(identifier, mode == "equipment" or mode.startswith("hover:"))
    with job_lock:
        characters.load(identifier)
        if job.get("active"):
            raise ValueError("A capture is already running")
        generation += 1
        token = generation
        preview = None
        job = {
            "active": True,
            "status": "watching" if body.get("watch") else "countdown",
            "message": "Watching for the requested panel..." if body.get("watch") else f"Capturing in {delay:g} seconds. Follow the prompt in game.",
        }
        scan_executor.submit(perform, copy.deepcopy(body), token, stamp, delay)
        state = dict(job)
    import ocr_worker

    # Load OCR while the player lines up the first panel or item.
    ocr_worker.warm()
    return jsonify(state)


@dataclass
class WatchStep:
    previous: object
    partial_since: float | None
    current: object
    message: str
    stable: bool


def _watch_step(body, preview, previous, partial_since, started):
    """Decide whether the latest preview is a confirmed, stable match."""
    from watching import acceptable, signature

    if preview is None:
        message = "Watching: " + job.get("message", "Waiting for the requested panel.")
        return WatchStep(None, None, None, message, False)
    result = preview["result"]
    current = signature(result)
    partial = bool(result.get("values") and result.get("errors"))
    if partial and partial_since is None:
        partial_since = started
    elif not partial:
        partial_since = None
    settling = partial and started - partial_since < 10
    if not ((acceptable(result) or (partial and not settling)) and current != body.get("exclude")):
        message = ("Waiting for a clear reading; move the cursor off panel text. " + result["errors"][0]
                   if settling else "Waiting for the requested panel or a different item.")
        return WatchStep(None, partial_since, current, message, False)
    if previous == current:
        return WatchStep(previous, partial_since, current, "", True)
    return WatchStep(current, partial_since, current, "Recognized; checking a second frame?", False)


def _finish_stable_scan(body, result, current):
    global job
    from watching import scan_can_save

    if not scan_can_save(body, result):
        job["message"] = "Recognized. Confirm the slot or stat identity before saving."
        return
    try:
        with app.app_context():
            save_scan()
        job["signature"] = current
        job["result"] = result
    except Exception as exc:
        job = {"active": False, "status": "error", "message": str(exc)}


def _hover_saver(icons):
    """Save a clean background read, with the icon cut when its tooltip was captured."""
    from equipment_save import save

    def store(character, result):
        with characters.lock, profiles.lock:
            save(characters.load(character), result, icons)
    return store


def _hover_watch(body, token):
    """Capture a hovered item's tooltip the moment it appears; OCR runs in the background queue.

    "hover:any" accepts whichever of body["slots"] is hovered, in any order.
    """
    global job
    import hover_queue
    import scan_worker

    while True:
        with job_lock:
            if token != generation:
                return
        try:
            slot, second, icons = scan_worker.call("hover_step", body)
        except (ImportError, AttributeError, TypeError) as exc:
            with job_lock:
                if token == generation:
                    job = {"active": False, "status": "error", "fatal": True, "message": str(exc)}
            return
        except Exception as exc:
            with job_lock:
                if token != generation:
                    return
                job = {"active": True, "status": "watching", "message": str(exc)}
            # About 8 checks a second keeps the game smooth on slower machines.
            time.sleep(0.12)
            continue
        with job_lock:
            if token != generation:
                return
            hover_queue.submit(body["character"], slot, second, _hover_saver(icons))
            job = {
                "active": False,
                "status": "captured",
                "slot": slot,
                "message": "Captured. Reading in the background; hover the next item.",
            }
        return


def _process_character_capture(body, image, baseline, result=None):
    mode = body["mode"]
    if result is None:
        from ocr_worker import read
        result = read(image, "tooltip" if mode.startswith("tooltip:") else mode)
    # Live panel/cursor checks happened before the frame entered the queue.
    result = _finalize_result(mode, {**body, "image": True}, image, None, result)
    if result.get("errors"):
        raise ValueError("; ".join(result["errors"]))
    if not result.get("values") and not result.get("links"):
        raise ValueError("No readings found. Scan this step again.")
    _save_character_result(body, result, baseline)


def _save_character_result(body, result, baseline=None):
    # Same order as /api/scan/save: a scanned level is also copied onto the character profile.
    with characters.lock, profiles.lock:
        current = profiles.load(body["character"])
        if baseline is None:
            baseline = copy.deepcopy(current.get("manual_versions", {}))
        values, shine = result.get("values", {}), None
        if result.get("shine_page"):
            from scouter.shine_levels import prepare_save
            values, shine = prepare_save(current, result["shine_page"], body.get("session"), baseline)
        if any(current.get("manual_versions", {}).get(key) != baseline.get(key) for key in values):
            raise ValueError("These inputs changed during processing. Scan this step again.")
        profiles.save_scan(body["character"], values, result.get("errors", []), profiles.now(),
                           links=result.get("links"), shine=shine)


def _character_watch(body, token):
    global job
    import hover_queue
    import scan_worker

    while True:
        with job_lock:
            if token != generation:
                return
        try:
            profile = profiles.load(body["character"])
            second, result = scan_worker.call("character_step", body, profile["class_info"])
            with job_lock:
                if token != generation:
                    return
                baseline = copy.deepcopy(profile.get("manual_versions", {}))
                hover_queue.submit_task(body["character"], body["mode"],
                                        lambda: _process_character_capture(body, second, baseline, result))
                job = {"active": False, "status": "captured", "message": "Captured. Processing in the background.", "result": result}
            return
        except Exception as exc:
            with job_lock:
                if token != generation:
                    return
                fatal = isinstance(exc, (ImportError, AttributeError, TypeError))
                job = {"active": not fatal, "status": "error" if fatal else "watching", "message": str(exc)}
            if fatal:
                return
            time.sleep(0.2)


def _preview_stamp(identifier, gear, current=None):
    """What a reviewed scan must still match when saved. A gear scan ignores the
    character's level, which Scouter scans and edits now update independently."""
    if current is None:
        current = characters.load(identifier) if gear else profiles.load(identifier)["inputs"]
    if gear:
        current = {k: v for k, v in current.items() if k != "level"}
    return profiles.fingerprint(current)


def perform(body, token, stamp, delay):
    global job
    import scan_worker

    try:
        with scan_worker.session():
            _perform(body, token, stamp, delay)
    except Exception as exc:
        # The scanner failed to start or stopped; don't leave the job looking active.
        with job_lock:
            if token == generation and job.get("active"):
                job = {"active": False, "status": "error", "message": str(exc)}
        raise


def _perform(body, token, stamp, delay):
    global job, preview

    watching = bool(body.get("watch")) and not body.get("image")
    if watching and body["mode"].startswith("hover:"):
        _hover_watch(body, token)
        return
    if watching and body.get("background") and body["mode"] != "equipment":
        _character_watch(body, token)
        return
    previous = None
    partial_since = None
    while True:
        started = time.monotonic()
        with job_lock:
            if token != generation:
                return
        perform_once(body, token, stamp, delay)
        with job_lock:
            if token != generation:
                return
            if not watching or job.get("fatal"):
                return
            step = _watch_step(body, preview, previous, partial_since, started)
            previous, partial_since = step.previous, step.partial_since
            if step.stable:
                job.update(active=False, status="review", signature=step.current)
                _finish_stable_scan(body, preview["result"], step.current)
                return
            preview = None
            job = {"active": True, "status": "watching", "message": step.message}
        # One worker, no queued frames. Slow OCR delays the next capture.
        while time.monotonic() - started < 0.25:
            with job_lock:
                if token != generation:
                    return
            time.sleep(0.05)
        delay = 0


def _wait_out_delay(token, delay):
    """Sleep until the countdown ends. Returns True if this attempt went stale meanwhile."""
    end = time.monotonic() + delay
    while time.monotonic() < end:
        with job_lock:
            if token != generation:
                return True
        time.sleep(0.05)
    return False


def _acquire_scan_image(body):
    """Capture or decode the source frame, verifying the expected hover slot stayed put."""
    import scan_worker

    image, before_pointer, body["_scan_scale"] = scan_worker.call("acquire", body)
    return image, before_pointer


def _tooltip_values(mode, values):
    prefix = mode.split(":")[1]
    return {
        "stat." + prefix + suffix: values[source]
        for suffix, source in [
            ("Base", "base"),
            ("Percent" if prefix == "atk" else "Per", "percent"),
            ("Abs", "unaffected"),
        ]
        if source in values
    }


def _weapon_values(body, values):
    attack = "MATT" if profiles.load(body["character"])["class_info"]["main"] == "INT" else "ATT"
    if attack not in values:
        raise ValueError("Weapon attack was not readable")
    return {"stat.weaponAtk": values[attack]}


def _hexa_values(body, values):
    info = profiles.load(body["character"])["class_info"]
    allowed = profiles.input_paths(info)
    return {k: v for k, v in values.items() if k in allowed}


def _finalize_result(mode, body, image, before_pointer, result):
    """Apply mode-specific hover verification and value reshaping to a raw read()."""
    if not body.get("image") and (mode.startswith(("hover:", "tooltip:")) or mode == "weapon"):
        import scan_worker

        info = profiles.load(body["character"])["class_info"] if mode.startswith("tooltip:") else None
        scan_worker.call("verify", body, image, before_pointer, info)
        result["slot_verified"] = True
    if mode.startswith("tooltip:"):
        result["values"] = _tooltip_values(mode, result["values"])
    if mode == "weapon":
        result["values"] = _weapon_values(body, result["values"])
    if mode == "hexa" or mode.startswith(("hexa_hover:", "shine:")):
        result["values"] = _hexa_values(body, result["values"])
    return result


def perform_once(body, token, stamp, delay):
    global job, preview
    try:
        if _wait_out_delay(token, delay):
            return
        image, before_pointer = _acquire_scan_image(body)
        with job_lock:
            if token != generation:
                return
            job.update(
                status="reading",
                message="Reading cropped regions. First use loads the OCR model and takes longer.",
            )
        import scan_worker
        from ocr_worker import read

        mode = body["mode"]
        result = read(image, "tooltip" if mode.startswith("tooltip:") else mode)
        result = _finalize_result(mode, body, image, before_pointer, result)
        png, icons = scan_worker.call("render", image, mode, result)
        with job_lock:
            if token != generation:
                return
            preview = {"body": body, "result": result, "stamp": stamp, "png": png, "icons": icons}
            job.update(
                active=bool(body.get("watch")),
                status="reading" if body.get("watch") else "review",
                message="Review the captured item and readings before saving.",
                result=result,
            )
    except Exception as exc:
        with job_lock:
            if token == generation:
                fatal = isinstance(exc, (ImportError, AttributeError, TypeError))
                job = {"active": bool(body.get("watch")) and not fatal,
                       "status": "error" if fatal or not body.get("watch") else "watching",
                       "fatal": fatal, "message": str(exc)}


@app.post("/api/scan/save")
def save_scan():
    global preview, job
    with job_lock, characters.lock, profiles.lock:
        if preview is None or job["status"] != "review":
            raise ValueError("Capture and review a scan first")
        body, result = preview["body"], preview["result"]
        identifier, mode = body["character"], body["mode"]
        gear = mode == "equipment" or mode.startswith("hover:")
        current = characters.load(identifier) if gear else profiles.load(identifier)["inputs"]
        if _preview_stamp(identifier, gear, current) != preview["stamp"]:
            raise ValueError("Profile changed after capture. Capture again before saving.")
        if gear:
            from equipment_save import save

            save(current, result, preview.get("icons"))
            message = "Equipment readings saved."
        else:
            _save_character_result(body, result)
            message = "Readings saved."
        preview = None
        job = {"active": False, "status": "saved", "message": message}
        return jsonify(job)


if __name__ == "__main__":
    import logging
    import urllib.request

    logging.basicConfig(level=logging.WARNING)
    if "--desktop" in sys.argv:
        from werkzeug.serving import make_server

        import ocr_worker
        import scan_worker

        # Capture and OCR each run in their own process, started for a scan and
        # closed after it; OCR runs at lower priority so capture stays responsive.
        ocr_worker.enable()
        scan_worker.enable()

        server = make_server("127.0.0.1", SERVER_PORT, app, threaded=True)
        SERVER_PORT = server.server_port
        from scouter import browser

        browser.configure(f"http://127.0.0.1:{SERVER_PORT}")
        threading.Thread(target=_warm_gear_values, daemon=True).start()
        print(f"HASCONE_READY {SERVER_PORT}", flush=True)
        server.serve_forever()
        sys.exit(0)
    # Clicking the launcher again opens the existing application.
    try:
        with urllib.request.urlopen("http://127.0.0.1:5001/api/health", timeout=1) as response:
            running = b'"hascone"' in response.read()
    except OSError:
        running = False
    if running:
        if "--no-browser" not in sys.argv:
            import webbrowser

            webbrowser.open("http://127.0.0.1:5001")
        sys.exit(0)
    if "--no-browser" not in sys.argv:
        import webbrowser

        threading.Timer(1, lambda: webbrowser.open("http://127.0.0.1:5001")).start()
    threading.Thread(target=_warm_gear_values, daemon=True).start()
    from scouter import browser

    browser.configure("http://127.0.0.1:5001")
    app.run(host="127.0.0.1", port=5001, debug=False, threaded=True)
