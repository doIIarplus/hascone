"""Human verification in an installed browser, using only Hascone's own profile.

The site handles its challenge normally. After verification, the local browser
protocol reads the site's session and already-loaded public configuration. No
scripts are injected, and the browser closes before any calculation is sent.
"""

import asyncio
import base64
import contextlib
import ctypes
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from curl_cffi import requests
from curl_cffi.const import CurlOpt
from curl_cffi.requests.websockets import WebSocketError, WebSocketTimeout

from scouter import session
from scouter.browser import PAGE, SITE

# MapleScouter has moved its input page before; still recognize the earlier routes.
INPUT_PAGES = frozenset({PAGE, SITE + "/en/manual/input", SITE + "/en/input"})
TIMEOUT = 280
_lock = threading.Lock()
_configuration = None


def executable():
    """Prefer the default browser when it supports the Chromium protocol."""
    candidates = []
    if os.name == "nt":
        size = ctypes.c_ulong(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        # ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE. Never parse a shell command.
        if ctypes.windll.shlwapi.AssocQueryStringW(0x1000, 2, "https", "open", buffer, ctypes.byref(size)) == 0:
            candidates.append(Path(buffer.value))
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            candidates.extend(Path(root) / tail for tail in (
                "Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe",
            ))
    for candidate in candidates:
        if candidate.name.lower() in {"chrome.exe", "msedge.exe"} and candidate.is_file():
            return candidate
    raise ValueError("Install Chrome or Microsoft Edge to verify MapleScouter, or use Export to MapleScouter.")


def arguments(browser, profile, port):
    return [
        str(browser), f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        # Chromium's blank-password probe caused local Windows account lockouts.
        # Keep this on EVERY browser launch, including Edge and warm profiles.
        # Edge otherwise signs the profile into the Windows account on its own, then syncs the
        # person's extensions and history into it. Chromium reads one --disable-features only.
        "--disable-features=AutofillAiWalletPrivatePasses,msImplicitSignin",
        "--disable-sync", "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
        "--mute-audio", "--new-window", PAGE,
    ]


def environment():
    """Hascone's environment without Windows compatibility layers.

    Windows can start Hascone with __COMPAT_LAYER set (for example DetectorsAppHealth) and
    the browser inherits it. Edge then relaunches itself without the layer and the launched
    process exits at once, so verification would report the browser closed or still open."""
    return {k: v for k, v in os.environ.items() if k.upper() != "__COMPAT_LAYER"}


def _check(cancelled, process=None, deadline=None):
    if cancelled.is_set():
        raise ValueError("Calculation cancelled")
    if process is not None and process.poll() is not None:
        raise ValueError("The MapleScouter browser was closed. Retry to verify again.")
    if deadline is not None and time.monotonic() >= deadline:
        raise ValueError("MapleScouter verification timed out. Retry or use Export to MapleScouter.")


def _stop(process):
    """Only stop the process tree we launched with the dedicated app profile."""
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=5, check=False)
        else:
            process.kill()
        process.wait(timeout=5)


STILL_OPEN = "A MapleScouter browser window from an earlier verification is still open. Close it, then retry."


def _in_use(profile):
    """Chromium holds the profile's lockfile open, unshared, while a browser runs on it (Windows)."""
    try:
        with open(profile / "lockfile", "rb"):
            return False
    except FileNotFoundError:
        return False
    except PermissionError:
        return True


def _profile_processes(profile, name):
    """Browser processes launched on exactly this profile: never the user's own browser."""
    import pythoncom
    import win32com.client

    def query():
        rows = win32com.client.GetObject("winmgmts:root\\cimv2").ExecQuery(
            "SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name = '%s'" % name)
        return [(int(row.ProcessId), str(row.CommandLine or "")) for row in rows]

    pythoncom.CoInitialize()
    try:
        found = query()  # Its COM objects are released on return, before COM is uninitialized.
    finally:
        pythoncom.CoUninitialize()
    return _launched_on(profile, found)


def _launched_on(profile, processes):
    """The browser (not helper) processes among (pid, command line) whose profile is exactly this one."""
    # Hascone's launch quotes the whole argument; Edge's own relaunch quotes only the path.
    flag = re.compile(r'--user-data-dir="?' + re.escape(str(profile)) + r'(?=["\s]|$)', re.IGNORECASE)
    return [pid for pid, line in processes if flag.search(line) and "--type=" not in line]


def _release_profile(profile, name, cancelled):
    """Close a browser left open on Hascone's profile, such as when Hascone closed during verification.

    While one is open, Chromium hands every new launch on the profile to it and the launched process
    exits at once, so verification could never start again."""
    if os.name != "nt" or not _in_use(profile):
        return
    with contextlib.suppress(Exception):  # Unable to look: the check below still reports it.
        for pid in _profile_processes(profile, name):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=5, check=False)
    deadline = time.monotonic() + 5
    while _in_use(profile):
        _check(cancelled)
        if time.monotonic() >= deadline:
            raise ValueError(STILL_OPEN)
        time.sleep(0.1)


PROFILE = "scouter-signed-out-"
# Profiles before sign-in and sync were turned off: Edge may have signed them into the Windows account.
# Each browser Hascone can use had its own, and the browser used can change with the default browser.
RETIRED_PROFILE = "scouter-browser-"
BROWSERS = ("msedge", "chrome")


def _retire(cancelled):
    """Delete the retired profiles once, closing a browser still open on one first.

    A retired profile never blocks verification, which runs on a different profile: one that
    can't be freed yet is left for the next verification to retry."""
    for stem in BROWSERS:
        profile = (Path("cache") / (RETIRED_PROFILE + stem)).resolve()
        if not profile.is_dir():
            continue
        try:
            _release_profile(profile, stem + ".exe", cancelled)
        except ValueError:
            if cancelled.is_set():
                raise
            continue
        shutil.rmtree(profile, ignore_errors=True)


def capture(cancelled, renew=False):
    """Return public configuration; install the session only after closing."""
    from scouter.browser import ensure_network_allowed
    global _configuration
    ensure_network_allowed()
    _check(cancelled)
    while not _lock.acquire(timeout=0.1):
        _check(cancelled)
    try:
        if not renew and _configuration and session.available():
            return _configuration
        browser = executable()
        profile = (Path("cache") / (PROFILE + browser.stem.lower())).resolve()
        _retire(cancelled)
        profile.mkdir(parents=True, exist_ok=True)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        _release_profile(profile, browser.name, cancelled)
        _check(cancelled)
        process = subprocess.Popen(arguments(browser, profile, port), env=environment(),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                configuration, credentials = runner.run(_capture(process, port, cancelled, renew))
        except ValueError as exc:
            # The launched process handed its window to another browser on this profile and exited:
            # that window is still open, so "closed" would be wrong.
            if process.poll() == 0 and _in_use(profile):
                raise ValueError(STILL_OPEN) from exc
            raise
        finally:
            _stop(process)
        _check(cancelled)
        session.install(credentials)
        _configuration = configuration
        return configuration
    except (OSError, requests.RequestsError, WebSocketError, TimeoutError) as exc:
        # Browser protocol errors can include storage data; never surface them.
        raise ValueError("Could not connect to the MapleScouter browser. Retry or use Export to MapleScouter.") from exc
    finally:
        _lock.release()


class ProtocolError(Exception):
    pass


class Protocol:
    def __init__(self, ws, process, cancelled, deadline):
        self.ws, self.process, self.cancelled, self.deadline = ws, process, cancelled, deadline
        self.identifier = 0

    async def call(self, method, params=None, target=None):
        _check(self.cancelled, self.process, self.deadline)
        self.identifier += 1
        message = {"id": self.identifier, "method": method, "params": params or {}}
        if target:
            message["sessionId"] = target
        await asyncio.wait_for(self.ws.send_json(message), timeout=5)
        deadline = min(self.deadline, time.monotonic() + 8)
        while True:
            _check(self.cancelled, self.process, deadline)
            try:
                response = await self.ws.recv_json(timeout=0.25)
            except WebSocketTimeout:
                continue
            if response.get("id") == self.identifier:
                if "error" in response:
                    raise ProtocolError("The browser could not read the MapleScouter page.")
                return response.get("result", {})

    async def close(self):
        # Closing must work after cancellation, timeouts, and normal completion.
        self.identifier += 1
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.ws.send_json({"id": self.identifier, "method": "Browser.close"}), 1)


def _endpoint(value, port):
    parsed = urlsplit(value)
    if (parsed.scheme != "ws" or parsed.hostname != "127.0.0.1" or parsed.port != port
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not re.fullmatch(r"/devtools/browser/[A-Za-z0-9-]+", parsed.path)):
        raise ValueError("Invalid local verification browser address")
    return value


def _cookies(values):
    return [c for c in values if c.get("domain", "").lstrip(".") in {
        "maplescouter.com", "api.maplescouter.com",
    }]


def _verified(cookies):
    return any(c.get("name") == "sc_tok" and c.get("value")
               and c.get("expires", 0) > time.time() + 60 for c in cookies)


def _input_page(url):
    # Anchors and query parameters don't change the page's trusted origin/path.
    return urlsplit(url)._replace(query="", fragment="").geturl() in INPUT_PAGES


async def _configuration_from_page(protocol, target):
    from scouter.browser import allowed
    tree = (await protocol.call("Page.getResourceTree", target=target))["frameTree"]
    if not _input_page(tree.get("frame", {}).get("url", "")):
        return None
    resources = {r["url"] for r in tree.get("resources", []) if allowed("GET", r["url"])
                 and urlsplit(r["url"]).path.endswith(".js")}
    for url in sorted(resources, key=lambda u: ("/8153-" not in u, u))[:40]:
        try:
            resource = await protocol.call("Page.getResourceContent", {
                "frameId": tree["frame"]["id"], "url": url,
            }, target)
        except ProtocolError:
            continue  # A script can appear before its response finishes loading.
        content = resource.get("content", "")
        if resource.get("base64Encoded"):
            content = base64.b64decode(content, validate=True).decode("utf-8")
        match = re.search(r'"api-key"\s*:\s*"([^"\n]+)"', content)
        if match and "https://api.maplescouter.com" in content:
            key = match[1]
            if len(key) <= 1000 and "\r" not in key:
                return {"api_key": key}
    return None


async def _read_session(protocol, renew):
    version = await protocol.call("Browser.getVersion")
    target = None
    configuration = None
    renewed = not renew
    while True:
        # Before verification, only inspect cookie metadata and page addresses;
        # don't enable script debugging or interfere with the human challenge.
        cookies = _cookies((await protocol.call("Storage.getCookies")).get("cookies", []))
        if not target and _verified(cookies):
            pages = (await protocol.call("Target.getTargets")).get("targetInfos", [])
            page = next((p for p in pages if p.get("type") == "page" and _input_page(p.get("url", ""))), None)
            if page:
                target = (await protocol.call("Target.attachToTarget", {
                    "targetId": page["targetId"], "flatten": True,
                }))["sessionId"]
                await protocol.call("Page.enable", target=target)
        if target:
            if not configuration:
                configuration = await _configuration_from_page(protocol, target)
            if configuration and not renewed:
                # Renew only this app profile's site token. The site's own page
                # runs verification again; no challenge interaction is scripted.
                await protocol.call("DOMStorage.removeDOMStorageItem", {
                    "storageId": {"securityOrigin": SITE, "isLocalStorage": True}, "key": "sc_tok_exp",
                }, target)
                for cookie in cookies:
                    if cookie["name"] == "sc_tok":
                        await protocol.call("Network.deleteCookies", {
                            "name": "sc_tok", "domain": cookie["domain"], "path": cookie["path"],
                        }, target)
                await protocol.call("Page.reload", {"ignoreCache": True}, target)
                renewed = True
                cookies = []
            if configuration and _verified(cookies):
                credentials = {"user_agent": version["userAgent"], "cookies": [
                    {k: c[k] for k in ("name", "value", "domain", "path")} for c in cookies
                ]}
                return configuration, credentials
        await asyncio.sleep(0.2)


async def _capture(process, port, cancelled, renew):
    deadline = time.monotonic() + TIMEOUT
    async with requests.AsyncSession(curl_options={CurlOpt.PROXY: ""}) as client:
        while True:
            _check(cancelled, process, deadline)
            try:
                response = await client.get(f"http://127.0.0.1:{port}/json/version", timeout=0.5,
                                            allow_redirects=False)
                response.raise_for_status()
                endpoint = _endpoint(response.json()["webSocketDebuggerUrl"], port)
                break
            except requests.RequestsError:
                await asyncio.sleep(0.1)
        async with client.ws_connect(endpoint, timeout=3, max_message_size=16_000_000,
                                     curl_options={CurlOpt.PROXY: ""}) as ws:
            protocol = Protocol(ws, process, cancelled, deadline)
            try:
                return await _read_session(protocol, renew)
            except ProtocolError as exc:
                raise ValueError("Could not read MapleScouter in the browser. Retry verification.") from exc
            finally:
                await protocol.close()
