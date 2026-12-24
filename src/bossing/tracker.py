"""Weekly boss clears, crystal income and a drop diary for the roster.

Weekly bosses reset every Thursday at 00:00 UTC and Black Mage on the 1st of
each month. Each character sells at most 14 weekly crystals (the most valuable
count) and each world at most 180 crystals of any kind a week.
"""
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from utils.payload_data import read_payload_json

PATH = Path("configs/bossing.json")
lock = threading.RLock()

# Nexon ranking world IDs for GMS NA. Heroic worlds pay five times the crystal value.
# Challenger worlds are seasonal and unranked, so Nexon never reports them: their
# IDs are this app's own, chosen far above Nexon's, and only custom characters or
# the Bossing page's world picker set them.
WORLDS = {
    1: "Bera",
    19: "Scania",
    45: "Kronos",
    70: "Hyperion",
    901: "Challenger (Heroic)",
    902: "Challenger (Interactive)",
}
HEROIC = {"Kronos", "Hyperion", "Challenger (Heroic)"}
WEEKLY_LIMIT = 14
WORLD_LIMIT = 180
DAILY_MAX = 7
HISTORY_WEEKS = 8
# Older saved clears have no category of their own. These bosses were weekly
# until GMS v.272 made them daily (or, for Easy Cygnus, removed it).
FORMERLY_WEEKLY = {"Easy Cygnus", "Normal Cygnus", "Hard Hilla", "Chaos Pink Bean"}


@lru_cache(maxsize=1)
def catalog():
    data = read_payload_json("src/bossing/data/bosses.json")
    return data, {boss["name"]: boss for boss in data["bosses"]}


@lru_cache(maxsize=1)
def drop_items():
    items = read_payload_json("src/bossing/data/drops.json")["items"]
    return items, {item["name"]: item for item in items}


PIRATES = {"AngelicBuster", "Ark", "Buccaneer", "Cannoneer", "Corsair", "Mechanic", "MoXuan", "Shade", "ThunderBreaker"}
MAIN_STAT_BRANCH = {"STR": "warrior", "Max HP": "warrior", "INT": "magician", "DEX": "bowman", "LUK": "thief"}


def branches(job):
    """Job branches whose class-locked drops (Eternal gear, Mitra's Rage) this class can use."""
    if job == "Xenon":
        return ["thief", "pirate"]
    if job in PIRATES:
        return ["pirate"]
    stats = next((row["main_stats"] for row in read_payload_json("src/flaming_data/classes.json") if row["class"] == job), [])
    return [MAIN_STAT_BRANCH[stats[0]]] if stats else []


def week_start(now):
    """The most recent Thursday 00:00 UTC at or before NOW."""
    now = now.astimezone(UTC)
    day = now.date() - timedelta(days=(now.weekday() - 3) % 7)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def month_start(now):
    now = now.astimezone(UTC)
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def _next_month(start):
    return datetime(start.year + start.month // 12, start.month % 12 + 1, 1, tzinfo=UTC)


def read():
    with lock:
        if not PATH.exists():
            return {"characters": {}, "drops": []}
        data = json.loads(PATH.read_text(encoding="utf-8"))
        data.setdefault("characters", {})
        data.setdefault("drops", [])
        by_name = catalog()[1]
        for state in data["characters"].values():
            # Early saves keyed choices by boss alone, and game updates move bosses
            # between categories (v.272 made Normal Cygnus daily): use today's key.
            # If that key is already taken, the choice that moved wins.
            bosses = {}
            for key, choice in state.get("bosses", {}).items():
                boss = by_name.get(f"{choice.get('difficulty')} {key.rpartition(':')[2]}")
                current = group(boss) if boss else key
                if current != key or current not in bosses:
                    bosses[current] = choice
            state["bosses"] = bosses
        return data


def _write(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=PATH.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        os.replace(name, PATH)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _character(data, identifier):
    return data["characters"].setdefault(identifier, {"world": None, "bosses": {}, "clears": {}})


def group(boss):
    """Choices are per boss and category: Zakum can be both a daily and a weekly boss."""
    return f"{boss['category']}:{boss['base']}"


def world_name(profile, state):
    """The world chosen on the Bossing page, else the one Nexon reported."""
    return state.get("world") or WORLDS.get(profile.get("world_id"))


_chosen_cache = (None, {})


def _chosen_worlds():
    """{character id: world chosen on the Bossing page}, re-read only when the file changes.

    Scouter loads every profile through this, so an unreadable Bossing file must
    not break it: the worlds Nexon reported are used instead.
    """
    global _chosen_cache
    try:
        stat = PATH.stat()
    except OSError:  # No Bossing file yet, or it can't be reached.
        return {}
    key = (str(PATH), stat.st_mtime_ns, stat.st_size)
    if _chosen_cache[0] != key:
        try:
            with lock:
                data = json.loads(PATH.read_text(encoding="utf-8"))
            chosen = {
                identifier: state["world"]
                for identifier, state in data.get("characters", {}).items()
                if isinstance(state, dict) and state.get("world") in WORLDS.values()
            }
        except (OSError, ValueError, AttributeError):
            chosen = {}
        _chosen_cache = (key, chosen)
    return _chosen_cache[1]


def world_of(profile):
    """The character's world name, or None when neither the user nor Nexon gave a known one."""
    return world_name(profile, {"world": _chosen_worlds().get(profile.get("id"))})


def is_reboot(world):
    """Heroic (Reboot) worlds, and unknown ones, which keep the previous Reboot default."""
    return world is None or world in HEROIC


def value(boss, party, world):
    """Mesos each party member receives for one crystal."""
    multiplier = catalog()[0]["heroic_multiplier"] if world in HEROIC or world is None else 1
    return boss["mesos"] * multiplier // party


def configure(identifier, *, world=..., bosses=..., remove_clears=(), now=None):
    """Save the character's world and enabled bosses ({"category:base": {difficulty, party}}).

    `remove_clears` names bosses whose clears this week are dropped in the same save."""
    if not isinstance(remove_clears, (list, tuple)) or not all(isinstance(name, str) for name in remove_clears):
        raise ValueError("Invalid clears to remove")
    _, by_name = catalog()
    with lock:
        data = read()
        state = _character(data, identifier)
        if world is not ...:
            if world is not None and world not in WORLDS.values():
                raise ValueError("Choose one of: " + ", ".join(WORLDS.values()) + ".")
            state["world"] = world
        if bosses is not ...:
            if not isinstance(bosses, dict):
                raise ValueError("Invalid boss selection")
            chosen = {}
            for key, choice in bosses.items():
                if not isinstance(choice, dict):
                    raise ValueError("Invalid boss selection")
                base = str(key).partition(":")[2]
                boss = by_name.get(f"{choice.get('difficulty')} {base}")
                if boss is None or group(boss) != key:
                    raise ValueError(f"Unknown boss: {choice.get('difficulty')} {base}")
                party = choice.get("party", 1)
                if type(party) is not int or not 1 <= party <= boss["party_max"]:
                    raise ValueError(f"{boss['name']} allows a party of 1 to {boss['party_max']}.")
                chosen[key] = {"difficulty": boss["difficulty"], "party": party}
            state["bosses"] = chosen
        week = week_start(now or datetime.now(UTC)).isoformat()
        for name in remove_clears:
            _remove_clear(state, week, name)
        _write(data)
        return state


def _remove_clear(state, week, name):
    clears = state["clears"].get(week, {})
    clears.pop(name, None)
    if not clears:
        state["clears"].pop(week, None)


def _shared(boss, clears, by_name):
    """This week's clears of BOSS on its other difficulties: they use up the same weekly (or daily) clears."""
    return {name: clear["count"] for name, clear in clears.items()
            if name != boss["name"] and name in by_name and by_name[name]["base"] == boss["base"]
            and _clear_category(name, clear, by_name) == boss["category"]}


def _monthly_clear_week(state, name, now):
    """The week key in which a monthly boss was cleared this month, if any."""
    start = month_start(now)
    for week, clears in state["clears"].items():
        cleared = clears.get(name, {}).get("on")
        if cleared and start <= datetime.fromisoformat(cleared) < _next_month(start):
            return week
    return None


def set_clear(identifier, name, count, profile, now=None):
    """Record how many times NAME was cleared this week (dailies up to 7).

    A clear of a boss no longer on the character's list can only be removed (count 0).
    """
    now = now or datetime.now(UTC)
    _, by_name = catalog()
    boss = by_name.get(name)
    with lock:
        data = read()
        state = _character(data, identifier)
        week = week_start(now).isoformat()
        enabled = state["bosses"].get(group(boss)) if boss else None
        listed = enabled and enabled["difficulty"] == boss["difficulty"]
        if not listed and type(count) is int and count == 0 and name in state["clears"].get(week, {}):
            _remove_clear(state, week, name)
            _write(data)
            return
        if not boss or not enabled or enabled["difficulty"] != boss["difficulty"]:
            raise ValueError("Add this boss to the character's list first.")
        limit = DAILY_MAX if boss["category"] == "daily" else 1
        if type(count) is not int or not 0 <= count <= limit:
            raise ValueError(f"{name} can be cleared 0 to {limit} times a week.")
        saved = state["clears"].get(week, {})
        shared = _shared(boss, saved, by_name)
        if shared and count > max(saved.get(name, {}).get("count", 0), limit - sum(shared.values())):
            raise ValueError(f"This week's clears of {' and '.join(shared)} count toward {name}'s limit. Remove them to add more.")
        if boss["category"] == "monthly" and count:
            earlier = _monthly_clear_week(state, name, now)
            if earlier and earlier != week:
                raise ValueError(f"{name} was already cleared this month.")
        clears = state["clears"].setdefault(week, {})
        if count:
            price = value(boss, enabled["party"], world_name(profile, state))
            before = clears.get(name)
            # Clears already made keep their income when the party size changed since; only added ones use today's price.
            # One saved while the boss was still weekly is priced again: weekly and daily crystals differ.
            kept = _prices(before)[:count] if before and _clear_category(name, before, by_name) == boss["category"] else []
            prices = kept + [price] * (count - len(kept))
            clears[name] = {"category": boss["category"], "count": count, "mesos": prices[-1], "on": now.isoformat()}
            if len(set(prices)) > 1:
                clears[name]["prices"] = prices
        else:
            clears.pop(name, None)
        if not clears:
            state["clears"].pop(week)
        _write(data)


def _prices(clear):
    """What each clear of one saved entry pays; `prices` is only saved when they differ."""
    return clear.get("prices") or [clear["mesos"]] * clear["count"]


def _clear_category(name, clear, by_name):
    """The category a boss had when it was cleared; game updates can change it later."""
    if clear.get("category"):
        return clear["category"]
    return "weekly" if name in FORMERLY_WEEKLY else by_name.get(name, {}).get("category")


def _earned(clears, by_name):
    """Crystal values a character can sell from one week's clears."""
    weekly = sorted((c["mesos"] for name, c in clears.items() if _clear_category(name, c, by_name) == "weekly"), reverse=True)
    crystals = weekly[:WEEKLY_LIMIT]
    for name, clear in clears.items():
        category = _clear_category(name, clear, by_name)
        if category == "daily":
            crystals += _prices(clear)
        elif category == "monthly":
            crystals.append(clear["mesos"])
    return crystals


def _possible(clears, bosses, by_name):
    """This week's income if every clear the listed bosses have left is also made."""
    projected = dict(clears)
    for boss in bosses:
        left = 0 if boss["cleared_this_month"] else boss["limit"] - boss["count"]
        if left > 0:
            projected[f"{boss['name']} left"] = {"category": boss["category"], "count": left, "mesos": boss["value"]}
    return sum(_earned(projected, by_name))


def summary(profiles, now=None):
    """Everything the Bossing page shows for the current week."""
    now = now or datetime.now(UTC)
    data, by_name = catalog()
    week = week_start(now)
    stored = read()
    rows, worlds = [], {}
    for profile in profiles:
        state = stored["characters"].get(profile["id"], {"world": None, "bosses": {}, "clears": {}})
        world = world_name(profile, state)
        clears = state["clears"].get(week.isoformat(), {})
        bosses = []
        for key, choice in state["bosses"].items():
            boss = by_name.get(f"{choice['difficulty']} {key.partition(':')[2]}")
            if boss is None or group(boss) != key:
                continue
            done = clears.get(boss["name"], {}).get("count", 0)
            earlier = boss["category"] == "monthly" and not done and _monthly_clear_week(state, boss["name"], now)
            shared = _shared(boss, clears, by_name)
            limit = DAILY_MAX if boss["category"] == "daily" else 1
            bosses.append({
                **boss,
                "party": choice["party"],
                "value": value(boss, choice["party"], world),
                "count": done,
                "limit": max(done, limit - sum(shared.values())),
                "shared": [{"name": name, "count": n} for name, n in sorted(shared.items())],
                "cleared_this_month": bool(earlier),
            })
        bosses.sort(key=lambda b: ({"weekly": 0, "monthly": 1, "daily": 2}[b["category"]], -b["value"], b["name"]))
        # Clears this week of bosses no longer on the list (another difficulty was picked, or a game
        # update moved or removed the boss) still count as income, so the page lists them too.
        shown = {b["name"] for b in bosses}
        unlisted = {name: clear for name, clear in clears.items() if name not in shown}
        crystals = _earned(clears, by_name)
        possible = _possible(clears, bosses, by_name)
        worlds.setdefault(world or "Unknown", []).extend(crystals)
        rows.append({
            "id": profile["id"],
            "name": profile["name"],
            "class": profile["class"],
            "branches": branches(profile["class"]),
            "level": profile.get("level"),
            "world": world,
            "world_chosen": state.get("world") is not None,
            "bosses": bosses,
            "unlisted": [{"name": name, "count": c["count"], "mesos": sum(_prices(c))} for name, c in sorted(unlisted.items())],
            "earned": sum(crystals),
            "possible": possible,
            "weekly_selected": sum(1 for b in bosses if b["category"] == "weekly"),
            "weekly_cleared": sum(1 for b in bosses if b["category"] == "weekly" and b["count"] >= b["limit"]),
            "done": bool(bosses) and all(b["count"] >= b["limit"] or b["cleared_this_month"] for b in bosses),
        })
    history = []
    for offset in range(HISTORY_WEEKS):
        start = week - timedelta(weeks=offset)
        total = sum(
            sum(_earned(state["clears"].get(start.isoformat(), {}), by_name))
            for state in stored["characters"].values()
        )
        history.append({"week": start.date().isoformat(), "mesos": total})
    return {
        "week": week.isoformat(),
        "reset": (week + timedelta(weeks=1)).isoformat(),
        "monthly_reset": _next_month(month_start(now)).isoformat(),
        "weekly_limit": WEEKLY_LIMIT,
        "world_limit": WORLD_LIMIT,
        "worlds": [{"world": w, "crystals": len(v), "over": max(0, len(v) - WORLD_LIMIT)} for w, v in worlds.items() if v],
        "characters": rows,
        "history": history,
        "catalog": data["bosses"],
        "heroic_multiplier": data["heroic_multiplier"],
        "world_names": list(WORLDS.values()),
        "heroic": sorted(HEROIC),
        "drops": stored["drops"],
        "drop_items": drop_items()[0],
    }


def _drop(body, roster):
    _, items = drop_items()
    character = body.get("character")
    if character not in roster:
        raise ValueError("Choose a character from your roster.")
    item = items.get(body.get("item"))
    if item is None:
        raise ValueError("Choose an item from the list.")
    try:
        on = date.fromisoformat(str(body.get("date")))
    except ValueError as exc:
        raise ValueError("Enter the date of the drop.") from exc
    note = str(body.get("note") or "").strip()
    if len(note) > 200:
        raise ValueError("Keep the note under 200 characters.")
    return {"character": character, "item": item["name"], "boss": item["boss"], "date": on.isoformat(), "note": note}


def add_drop(body, roster):
    entry = {"id": uuid.uuid4().hex, **_drop(body, roster)}
    with lock:
        data = read()
        data["drops"].append(entry)
        _write(data)
    return entry


def update_drop(identifier, body, roster):
    with lock:
        data = read()
        entry = next((d for d in data["drops"] if d["id"] == identifier), None)
        if entry is None:
            raise ValueError("That drop no longer exists.")
        entry.update(_drop(body, roster))
        _write(data)
    return entry


def delete_drop(identifier):
    if not re.fullmatch(r"[a-f0-9]{32}", identifier or ""):
        raise ValueError("Invalid drop")
    with lock:
        data = read()
        data["drops"] = [d for d in data["drops"] if d["id"] != identifier]
        _write(data)


def forget(identifier):
    """Remove a deleted character's clears, settings and drops."""
    with lock:
        data = read()
        if data["characters"].pop(identifier, None) is None and not any(d["character"] == identifier for d in data["drops"]):
            return
        data["drops"] = [d for d in data["drops"] if d["character"] != identifier]
        _write(data)
