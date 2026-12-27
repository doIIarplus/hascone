"""Bounded client for the same public calculation API used by MapleScouter."""

import copy
import re
import threading
import time
from html.parser import HTMLParser
from urllib.parse import quote

import requests

from scouter import browser, settings
from scouter.hexa_order import validate_resource

SITE = "https://maplescouter.com"
API = "https://api.maplescouter.com"

# api.maplescouter.com sits behind a Cloudflare WAF that answers bare HTTP
# clients (e.g. python-requests) with a 403 challenge page. These headers are
# captured from the site's own browser traffic; with them the same requests
# reach the API. Keep them in sync with a real Chrome request to
# maplescouter.com if the WAF starts blocking again.
_BROWSER_HEADERS = {
    "accept": "*/*",
    "accept-language": "en-US,en;q=0.9",
    "cache-control": "public, max-age=300",
    "origin": SITE,
    "priority": "u=1, i",
    "referer": SITE + "/",
    "sec-ch-ua": '"Google Chrome";v="155", "Chromium";v="155", "Not(A:Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36"
    ),
}
_lock = threading.Lock()
_headers = None
_headers_at = 0
_previous = 0


def get_json(response):
    if response.status_code >= 400:
        raise ValueError(f"MapleScouter returned HTTP {response.status_code}. Please try again later.")
    try:
        value = response.json()
    except ValueError as exc:
        raise ValueError("MapleScouter returned an unreadable response") from exc
    if not isinstance(value, dict):
        raise ValueError("MapleScouter response format changed")
    return value


def public_headers(cancelled):
    global _headers, _headers_at
    if _headers and time.monotonic() - _headers_at < 3600:
        return _headers
    browser.ensure_network_allowed()

    if browser.enabled():
        response = browser.request("CONFIG", browser.PAGE, {}, cancelled)
        key = get_json(response).get("api_key")
        if not isinstance(key, str) or not key or len(key) > 1000 or "\r" in key or "\n" in key:
            raise ValueError("MapleScouter client configuration changed; the integration needs an update")
        _headers = {**_BROWSER_HEADERS, "content-type": "application/json", "api-key": key}
        _headers_at = time.monotonic()
        return _headers

    class Scripts(HTMLParser):
        def __init__(self):
            super().__init__()
            self.paths = []

        def handle_starttag(self, tag, attrs):
            src = dict(attrs).get("src", "")
            if tag == "script" and re.fullmatch(r"/_next/static/chunks/[A-Za-z0-9_./%()\-]+\.js", src):
                self.paths.append(src)

    def download(url):
        if cancelled.is_set():
            raise ValueError("Calculation cancelled")
        if browser.enabled():
            response = browser.request("GET", url, {}, cancelled)
        else:
            response = requests.get(url, headers=cookie_headers(), timeout=(10, 20), allow_redirects=False)
            if response.headers.get("cf-mitigated") == "challenge":
                response = browser.request("GET", url, {}, cancelled)
        if response.status_code != 200:
            raise ValueError(f"Could not read MapleScouter client (HTTP {response.status_code})")
        return response.text

    scripts = Scripts()
    scripts.feed(download(browser.PAGE))
    for path in sorted(set(scripts.paths), key=lambda p: ("/8153-" not in p, p))[:40]:
        content = download(SITE + path)
        match = re.search(r'"api-key"\s*:\s*"([^"\n]+)"', content)
        if match and API in content:
            if browser.enabled():
                browser.finish_client(cancelled)
            _headers = {
                **_BROWSER_HEADERS,
                "content-type": "application/json",
                "api-key": match[1],
            }
            _headers_at = time.monotonic()
            return _headers
    raise ValueError("MapleScouter client configuration changed; the integration needs an update")


def optimizer_body(user, result, resource="fragments"):
    validate_resource(resource)
    user = copy.deepcopy(user)
    hexa = user["hexa"]
    hexa.update(
        character_class=user["stat"]["myClass"],
        hexaSkill={
            k: int(v) for k, v in hexa.items() if k.startswith(("skillCore", "masteryCore", "reinCore"))
        },
        hexaSkill_general={
            "generalCore1": 0,
            **{k: int(v) for k, v in hexa.items() if k.startswith("generalCore")},
        },
        hexaSkill_used={"sole_Erda": result["hexaUsed"][0], "sole_ErdaPrice": result["hexaUsed"][1]},
        hexaStat_opened=int(hexa.get("hexaStat", 0)) > 0,
    )
    return {
        "myHexa": hexa,
        "specEff": result["specEfficiency"],
        "sole": resource == "sol_erda",
        "merType": result.get("mercedesBuildType", 0),
        "start": True,
        "cycle": "3",
        "userStat": user,
        "id": "",
    }


def cookie_headers():
    """Optional browser cookie from the Scouter settings, if the user saved one.

    Read on every request: a pasted cookie can expire and be replaced, and it
    must not wait out the one-hour api-key header cache.
    """
    cookie = settings.read()["cookie"]
    return {"cookie": cookie} if cookie else {}


def _post(endpoint, body, headers, cancelled):
    global _previous, _headers
    browser.ensure_network_allowed()
    if cancelled.wait(max(0, 6 - (time.monotonic() - _previous))):
        raise ValueError("Calculation cancelled")
    _previous = time.monotonic()
    try:
        if browser.enabled():
            response = browser.request("POST", API + endpoint, headers, cancelled, body)
        else:
            response = requests.post(
                API + endpoint,
                json=body,
                headers={**headers, **cookie_headers()},
                timeout=(10, 45),
                allow_redirects=False,
            )
            if response.headers.get("cf-mitigated") == "challenge":
                response = browser.request("POST", API + endpoint, headers, cancelled, body)
    except requests.RequestException as exc:
        raise ValueError("Could not reach MapleScouter. Your inputs are saved; try again later.") from exc
    if cancelled.is_set():
        raise ValueError("Calculation cancelled")
    if response.status_code in (401, 403):
        _headers = None
    return get_json(response)


def damage(user, cancelled):
    """One full-input calculation, without the unrelated HEXA order request."""
    with _lock:
        return _post(browser.CALC + "dmg", {"userStat": user}, public_headers(cancelled), cancelled)


def validate_score(result):
    if not isinstance(result, dict):
        raise ValueError("MapleScouter returned an unreadable calculation")
    score = result.get("boss380_hexaStat")
    if isinstance(score, (int, float)) and score < 0:
        messages = {
            -6: "MapleScouter requires 100% critical rate. Prepare your bossing preset and buffs, then rescan Character Info. Your scanned inputs are saved.",
            -2: "MapleScouter rejected the ignore-defense value. Review IED and the selected buffs.",
            -4: "MapleScouter rejected the inputs. Review the scanned stats and manual settings.",
            -5: "MapleScouter reports an impossible stat setup. Review the scanned stats and manual settings.",
        }
        raise ValueError(messages.get(score, f"MapleScouter rejected this setup (code {score}). Review the inputs."))
    if not all(k in result for k in ("boss380_hexaStat", "specEfficiency", "hexaUsed")):
        raise ValueError("MapleScouter did not return a supported HEXA score for these inputs")


def _hexa_order(user, result, headers, cancelled, resource):
    order = _post(
        browser.CALC + "hexa-order?class=" + quote(user["stat"]["myClass"]),
        optimizer_body(user, result, resource), headers, cancelled,
    )
    if not isinstance(order.get("class_hexa"), list):
        raise ValueError("MapleScouter did not return an upgrade order")
    return order


def hexa_order(user, result, cancelled, resource):
    """Fetch only the requested route, reusing the saved damage calculation."""
    validate_resource(resource)
    with _lock:
        return _hexa_order(user, result, public_headers(cancelled), cancelled, resource)


def calculate(user, cancelled, progress):
    with _lock:
        headers = public_headers(cancelled)

        progress("Calculating HEXA score…")
        damage = _post(browser.CALC + "dmg", {"userStat": user}, headers, cancelled)
        result = damage.get("calculatedData")
        validate_score(result)
        progress("Calculating HEXA upgrade order…")
        # Preserve a successful score even if the second endpoint fails.
        try:
            order = _hexa_order(user, result, headers, cancelled, "fragments")
            error = None
        except (ValueError, KeyError, TypeError) as exc:
            order, error = None, str(exc)
        if cancelled.is_set():
            raise ValueError("Calculation cancelled")
        return {"damage": damage, "order": order, "order_error": error}


def simulate(body, cancelled):
    with _lock:
        headers = public_headers(cancelled)
        return _post(browser.CALC + "dmg-simulator", body, headers, cancelled)
