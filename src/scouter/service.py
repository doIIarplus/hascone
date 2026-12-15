"""Background Scouter API and calculation jobs."""

import copy
import threading
import uuid

from scouter import browser, client, input_versions, profiles
from scouter.boss_cuts import RUNS, with_boss_cuts

_lock = threading.RLock()
_job = {"active": False, "status": "idle", "message": ""}
_cancelled = threading.Event()


def state():
    with _lock:
        result = copy.deepcopy(_job)
        if result["active"] and browser.status():
            result["message"] = browser.status()
        return result


def connect():
    global _cancelled, _job
    with _lock:
        if _job["active"]:
            raise ValueError("Wait for the running Scouter job to finish, or stop it first.")
        _cancelled = threading.Event()
        _job = {"active": True, "status": "connecting", "kind": "connection",
                "message": "Opening the MapleScouter verification browser..."}
        threading.Thread(target=_connect, args=(_cancelled,), daemon=True, name="ScouterBrowser").start()
        return state()


def _connect(cancelled):
    try:
        browser.verify(cancelled)
        with _lock:
            _job.update(status="complete", message="MapleScouter is connected. You can calculate now.")
    except Exception as exc:
        with _lock:
            _job.update(status="stopped" if cancelled.is_set() else "error", message=str(exc))
    finally:
        with _lock:
            _job["active"] = False


def stop():
    _cancelled.set()
    return state()


def delete_result(identifier, record):
    """Remove a saved calculation, with its simulations; never while a job may read it."""
    with _lock:
        if _job["active"]:
            raise ValueError("Wait for the running Scouter job to finish before deleting a calculation.")
        with profiles.lock:
            data = profiles.load(identifier)
            kept = [row for row in data["history"] if row["id"] != record]
            if len(kept) == len(data["history"]):
                raise ValueError("Calculation not found")
            input_versions.forget(data, record)
            data["history"] = kept
            profiles.write(identifier, data)


def delete_simulation(identifier, record, run):
    """Remove one saved simulation from a calculation; its other simulations and saved checks stay."""
    _delete_run(identifier, record, run, "simulations", "Saved simulation not found")


def delete_swap_run(identifier, record, run):
    """Remove one saved item swap from a calculation; its other swaps and simulations stay."""
    _delete_run(identifier, record, run, "swap_runs", "Saved item swap not found")


def delete_hyper_run(identifier, record, run):
    """Remove one saved hyper stat check from a calculation."""
    _delete_run(identifier, record, run, "hyper_runs", "Saved hyper stat check not found")


def delete_hexa_stat_run(identifier, record, run):
    """Remove one saved HEXA Stat check from a calculation."""
    _delete_run(identifier, record, run, "hexa_stat_runs", "Saved HEXA Stat check not found")


def _delete_run(identifier, record, run, bucket, missing):
    with profiles.lock:
        data = profiles.load(identifier)
        baseline = next((row for row in data["history"] if row["id"] == record), None)
        runs = (baseline or {}).get(bucket, [])
        kept = [row for row in runs if row["id"] != run]
        if len(kept) == len(runs):
            raise ValueError(missing)
        baseline[bucket] = kept
        profiles.write(identifier, data)


def start(identifier):
    """Calculate these inputs with MapleScouter, even when they already have a saved result.

    Pressing Calculate asks for a new result: MapleScouter's formulas and boss list can change
    while the inputs stay the same."""
    global _cancelled, _job
    with _lock:
        if _job["active"]:
            raise ValueError("A Scouter calculation is already running")
        data = profiles.load(identifier)
        user = profiles.payload(data)
        digest = profiles.fingerprint(profiles.effective(data))
        _cancelled = threading.Event()
        _job = {
            "active": True,
            "status": "calculating",
            "profile": identifier,
            "message": "Connecting to MapleScouter…",
        }
        threading.Thread(
            target=_run, args=(identifier, user, digest, _cancelled), daemon=True, name="ScouterAPI"
        ).start()
        return state()


def _run(identifier, user, digest, cancelled):
    def progress(message):
        with _lock:
            _job["message"] = message

    try:
        from itemswap.service import _gear, weapon_name

        # The weapon worn for these stats, so Item swap counts its sets with it even after a newer gear scan.
        weapon = weapon_name(_gear(identifier))
        response = client.calculate(user, cancelled, progress)
        with profiles.lock:
            data = profiles.load(identifier)
            record = {
                "id": uuid.uuid4().hex,
                "created": profiles.now(),
                "fingerprint": digest,
                "input": user,
                "weapon": weapon,
                **response,
            }
            record = with_boss_cuts(record)
            history = data["history"]
            input_versions.calculated(data, record)
            # The same inputs calculated again replace the latest result rather than piling up, unless that
            # result holds something added to it since: a name, saved runs or HEXA routes.
            if history and _replaceable(history[-1], record, digest):
                history[-1] = record
            else:
                history.append(record)
            profiles.write(identifier, data)
        with _lock:
            _job.update(status="complete", message="Calculation saved.", result_id=record["id"])
    except Exception as exc:
        with _lock:
            _job.update(status="stopped" if cancelled.is_set() else "error", message=str(exc))
    finally:
        with _lock:
            _job["active"] = False


def _replaceable(record, new, digest):
    """A result for these inputs that holds nothing added after it was calculated, and that the new result
    loses nothing from: a failed upgrade order or boss estimate never replaces a working one."""
    def usable(r):
        return bool(r.get("order")), (r.get("boss_cuts") or {}).get("available") is not False

    return (record.get("fingerprint") == digest and not record.get("name") and not record.get("hexa_orders")
            and not any(record.get(bucket) for bucket in RUNS)
            and all(n or not o for o, n in zip(usable(record), usable(new), strict=True)))


def start_hexa_order(identifier, request):
    """Select a saved resource route, or calculate it once for this baseline."""
    from scouter.hexa_order import RESOURCES, saved_order, validate_resource

    global _cancelled, _job
    if (not isinstance(request, dict) or not {"result_id", "resource"} <= set(request)
            or set(request) - {"result_id", "resource", "refresh"}):
        raise ValueError("Choose a saved calculation and HEXA resource")
    resource = validate_resource(request["resource"])
    if type(request.get("refresh", False)) is not bool:
        raise ValueError("HEXA route refresh must be true or false")
    with _lock, profiles.lock:
        if _job["active"]:
            raise ValueError("A Scouter calculation is already running")
        data = profiles.load(identifier)
        record = next((row for row in data["history"] if row["id"] == request["result_id"]), None)
        if record is None:
            raise ValueError("Choose an existing saved calculation")
        cached = None if request.get("refresh", False) else saved_order(record, resource)
        if cached is None and not (record.get("input") and record.get("damage", {}).get("calculatedData")):
            raise ValueError("Calculate Scouter again; the saved inputs or damage result are unavailable")
        data["hexa_resource"] = resource
        profiles.write(identifier, data)
        _job = {
            "active": cached is None, "status": "calculating" if cached is None else "complete",
            "kind": "hexa_order", "profile": identifier, "baseline_id": record["id"], "resource": resource,
            "message": f"Calculating {RESOURCES[resource]} HEXA route…" if cached is None else "Loaded the saved HEXA route.",
        }
        if cached is not None:
            return state()
        baseline = {key: copy.deepcopy(record[key]) for key in ("id", "input", "damage")}
        _cancelled = threading.Event()
        threading.Thread(
            target=_run_hexa_order, args=(identifier, baseline, resource, _cancelled),
            daemon=True, name="ScouterHexaOrder",
        ).start()
        return state()


def _run_hexa_order(identifier, baseline, resource, cancelled):
    try:
        order = client.hexa_order(baseline["input"], baseline["damage"]["calculatedData"], cancelled, resource)
        with profiles.lock:
            if cancelled.is_set():
                raise ValueError("HEXA route calculation cancelled")
            data = profiles.load(identifier)
            record = next((row for row in data["history"] if row["id"] == baseline["id"]), None)
            if record is None:
                raise ValueError("The original calculation is no longer available")
            record.setdefault("hexa_orders", {})[resource] = {"order": order, "created": profiles.now()}
            profiles.write(identifier, data)
        with _lock:
            _job.update(status="complete", message="HEXA route saved.")
    except Exception as exc:
        with _lock:
            _job.update(status="stopped" if cancelled.is_set() else "error", message=str(exc))
    finally:
        with _lock:
            _job["active"] = False


def start_simulation(identifier, request):
    from scouter import simulator

    if not isinstance(request, dict) or not {"result_id", "changes"} <= set(request) <= {"result_id", "changes",
                                                                                       "settings"}:
        raise ValueError("Choose a saved calculation and enter stat changes")
    changes = simulator.validate(request["changes"])
    # Level, force, ring and HEXA skills and buffs that differ from the saved calculation's own inputs.
    settings = request.get("settings") or {}
    if settings:
        settings = simulator.clean_settings(settings, _baseline_input(identifier, request["result_id"]))
    return _start_simulation(identifier, request["result_id"], changes, "simulations",
                             {"settings": settings} if settings else {}, "Simulating stat changes…",
                             scenario={"settings": settings})


def _baseline_record(identifier, result_id):
    record = next((r for r in profiles.load(identifier)["history"] if r["id"] == result_id), None)
    if record is None or "input" not in record:
        raise ValueError("Choose an existing saved calculation")
    return record


def _baseline_input(identifier, result_id):
    return _baseline_record(identifier, result_id)["input"]


def start_swap_simulation(identifier, request):
    """One MapleScouter call for all enabled slot swaps and custom stat groups, saved as a swap run."""
    from itemswap import service as swap_service
    from itemswap import swap

    if not isinstance(request, dict) or set(request) != {"result_id", "config"}:
        raise ValueError("Choose a saved calculation and set up the item swap")
    config = copy.deepcopy(request["config"])
    data = profiles.load(identifier)
    record = _baseline_record(identifier, request["result_id"])
    user = record["input"]
    # Ring skills the baseline already had come from that calculation's own inputs, and its weapon from the record.
    context = swap_service.context(swap_service._gear(identifier), user, record)
    computed = swap.compute(data["class_info"], config, context)
    computed["blockers"].extend(swap.scenario_blockers(user, computed))
    if computed["blockers"]:
        raise ValueError(computed["blockers"][0])
    extra = {
        "config": config,
        "enabled_slots": swap.enabled_slots(config),
        "breakdown": {"slots": {k: v["delta"] for k, v in computed["slots"].items() if v["enabled"]},
                      "groups": [g for g in computed["groups"] if g["enabled"]],
                      "sets": computed["sets"], "rings": computed["rings"], "force": computed["force"]},
    }
    scenario = {"settings": swap.scenario(user, computed)}
    return _start_simulation(identifier, request["result_id"], computed["changes"], "swap_runs", extra,
                             "Simulating item swap…", scenario=scenario)


def start_hyper_verification(identifier, request):
    """One full MapleScouter calculation with the suggested hyper stats, saved as a hyper run."""
    from hyperstats import service as hyper

    return _start_check(identifier, request, hyper, "hyper_runs", "allocation",
                        "Checking hyper stats with MapleScouter…")


def start_hexa_stat_verification(identifier, request):
    """One full MapleScouter calculation with the suggested HEXA Stat lines, saved as a HEXA Stat run."""
    from hexastat import service as hexa

    return _start_check(identifier, request, hexa, "hexa_stat_runs", "layout",
                        "Checking HEXA Stat layout with MapleScouter…")


def _start_check(identifier, request, tab, bucket, noun, message):
    """Verify an optimizer tab's suggestion. `tab` is its service module (parse, evaluate, apply)."""
    from scouter import checks

    data = profiles.load(identifier)
    result_id, settings = tab.parse(request, data["class_info"])
    record = checks.record(data, result_id)
    result = tab.evaluate(data["class_info"], record, settings)
    if result["blockers"]:
        raise ValueError(result["blockers"][0])
    if result["already_optimized"]:
        raise ValueError(f"Already optimized: there's no other {noun} to check.")
    user = tab.apply(data["class_info"], record["input"], result)
    changes = {k: v for k, v in user["stat"].items() if v != record["input"]["stat"][k]}
    extra = {
        "settings": settings,
        "current": result["current"],
        "suggested": result["suggested"],
        "local_fd_percent": result["fd_percent"],
    }

    def fetch(cancelled):
        calculated = client.damage(user, cancelled).get("calculatedData")
        client.validate_score(calculated)
        return calculated

    return _start_simulation(identifier, result_id, changes, bucket, extra, message, fetch)


def _start_simulation(identifier, result_id, changes, bucket, extra, message, fetch=None, scenario=None):
    global _cancelled, _job
    from scouter import simulator

    with _lock:
        if _job["active"]:
            raise ValueError("A Scouter calculation is already running")
        data = profiles.load(identifier)
        record = next((r for r in data["history"] if r["id"] == result_id), None)
        if record is None or "input" not in record:
            raise ValueError("Choose an existing saved calculation")
        baseline = {k: copy.deepcopy(record[k]) for k in ("id", "input", "damage")}
        payload = None if fetch else simulator.body(baseline["input"], changes, **(scenario or {}))
        _cancelled = threading.Event()
        _job = {
            "active": True,
            "status": "calculating",
            "kind": "simulation",
            "profile": identifier,
            "result_id": record["id"],
            "message": message,
        }
        threading.Thread(
            target=_run_simulation,
            args=(identifier, baseline, changes, payload, _cancelled, bucket, extra, fetch),
            daemon=True,
            name="ScouterSimulator",
        ).start()
        return state()


def _run_simulation(identifier, baseline, changes, payload, cancelled, bucket="simulations", extra=None,
                    fetch=None):
    from scouter import simulator

    try:
        calculated = fetch(cancelled) if fetch else client.simulate(payload, cancelled)
        result = {
            "id": uuid.uuid4().hex,
            "created": profiles.now(),
            "changes": changes,
            "baseline_id": baseline["id"],
            "calculatedData": calculated,
            **(extra or {}),
            **simulator.comparison(baseline, calculated, payload["userStat"] if payload else None),
        }
        if cancelled.is_set():
            raise ValueError("Simulation cancelled")
        with profiles.lock:
            data = profiles.load(identifier)
            record = next((r for r in data["history"] if r["id"] == baseline["id"]), None)
            if record is None:
                raise ValueError("The original calculation is no longer available")
            record.setdefault(bucket, []).append(result)
            profiles.write(identifier, data)
        with _lock:
            _job.update(status="complete", message="Simulation saved.", simulation_id=result["id"])
    except Exception as exc:
        with _lock:
            _job.update(status="stopped" if cancelled.is_set() else "error", message=str(exc))
    finally:
        with _lock:
            _job["active"] = False


def start_suggestions(identifier):
    global _cancelled, _job
    from scouter import suggestions

    with _lock:
        if _job["active"]:
            raise ValueError("A Scouter calculation is already running")
        data = profiles.load(identifier)
        digest = profiles.fingerprint(profiles.effective(data))
        if not any(r.get("fingerprint") == digest for r in data["history"]):
            raise ValueError("Calculate Scouter with your current inputs before generating suggestions.")
        gear = suggestions.equipment(identifier)
        _cancelled = threading.Event()
        _job = {
            "active": True,
            "status": "calculating",
            "kind": "suggestions",
            "profile": identifier,
            "message": "Comparing flame, potential and Star Force upgrades…",
        }
        threading.Thread(
            target=_run_suggestions,
            args=(identifier, data, gear, _cancelled),
            daemon=True,
            name="ScouterSuggestions",
        ).start()
        return state()


def _run_suggestions(identifier, data, gear, cancelled):
    from scouter import suggestions

    def checkpoint():
        if cancelled.is_set():
            raise InterruptedError("Suggestions cancelled.")

    def progress(message):
        with _lock:
            _job["message"] = message

    try:
        result = suggestions.build(
            data, gear, checkpoint, progress, lambda user: client.damage(user, cancelled)
        )
        checkpoint()
        with profiles.lock:
            current = profiles.load(identifier)
            current["suggestions"] = result
            profiles.write(identifier, current)
        with _lock:
            _job.update(
                status="complete", message=f"Ranked {len(result['rows'])} upgrade options by FD per meso."
            )
    except Exception as exc:
        with _lock:
            _job.update(status="stopped" if cancelled.is_set() else "error", message=str(exc))
    finally:
        with _lock:
            _job["active"] = False


_suggestion_attempts = {}

def ensure_suggestions(identifier):
    """Start one comparison per saved baseline/gear/options revision, without repeat error loops."""
    from scouter import suggestions
    from starforce.cost import options
    with _lock:
        data = profiles.load(identifier)
        digest = profiles.fingerprint(profiles.effective(data))
        if not any(r.get("fingerprint") == digest for r in data["history"]):
            return {"active":False,"status":"needs_calculation","message":"Scan and calculate Scouter with your current inputs to unlock upgrade recommendations."}
        gear = suggestions.equipment(identifier)
        if not any(item.get("name") for item in gear.get("equipment",{}).values()):
            return {"active":False,"status":"needs_equipment","message":"Scan equipped gear to unlock upgrade recommendations."}
        sf = options(data.get("starforce_options"))
        key = profiles.fingerprint([digest,suggestions.signature(gear),sf,suggestions.MODEL_VERSION])
        saved = data.get("suggestions") or {}
        if (saved.get("fingerprint")==digest and saved.get("gear_fingerprint")==suggestions.signature(gear)
            and saved.get("starforce_options")==sf and saved.get("model_version")==suggestions.MODEL_VERSION):
            return {"active":False,"status":"complete","message":"Upgrade recommendations are up to date."}
        if _job["active"]:
            return {**state(),"status":"busy"}
        if _suggestion_attempts.get(identifier)==key:
            return {"active":False,"status":"needs_retry","message":_job.get("message") if _job.get("profile")==identifier else "Comparison was interrupted. Retry Compare upgrades."}
        _suggestion_attempts[identifier]=key
        return start_suggestions(identifier)
