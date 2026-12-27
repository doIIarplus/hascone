import asyncio
import threading
import time
from unittest.mock import Mock

import pytest

from scouter import browser, session
from scouter import desktop_browser as desktop


def run(coroutine):
    return asyncio.run(coroutine)


def cookie(name="sc_tok", domain=".maplescouter.com", value="synthetic", **extra):
    return {"name": name, "domain": domain, "value": value, "path": "/", "expires": time.time() + 600, **extra}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(session, "_credentials", None)
    monkeypatch.setattr(desktop, "_configuration", None)
    monkeypatch.setattr(browser, "_native", True)
    monkeypatch.setattr(browser, "_origin", "http://127.0.0.1:5001")


def test_browser_launch_is_visible_isolated_muted_and_has_logon_workaround(tmp_path):
    args = desktop.arguments(tmp_path / "chrome.exe", tmp_path / "app-profile", 42001)
    assert f"--user-data-dir={tmp_path / 'app-profile'}" in args
    # One --disable-features: Chromium ignores all but one, so both must stay in it.
    assert [a for a in args if a.startswith("--disable-features=")] == [
        "--disable-features=AutofillAiWalletPrivatePasses,msImplicitSignin"]
    assert "--disable-sync" in args
    assert "--disable-background-mode" in args
    assert "--mute-audio" in args
    assert "--remote-debugging-address=127.0.0.1" in args
    assert "--remote-debugging-port=42001" in args
    assert args[-2:] == ["--new-window", desktop.PAGE]
    assert not any("headless" in a or "automation" in a for a in args)


@pytest.mark.parametrize("url", ["ws://evil.test:42001/devtools/browser/test", "ws://127.0.0.1:1/devtools/browser/test",
                                "wss://127.0.0.1:42001/devtools/browser/test", "ws://user@127.0.0.1:42001/devtools/browser/test",
                                "ws://127.0.0.1:42001/devtools/page/test"])
def test_only_owned_loopback_browser_endpoint_is_accepted(url):
    with pytest.raises(ValueError, match="Invalid local"):
        desktop._endpoint(url, 42001)


def test_cookie_scope_and_expiry():
    values = [cookie(), cookie(domain="api.maplescouter.com"), cookie(domain="maplescouter.com.evil.test")]
    assert desktop._cookies(values) == values[:2]
    assert desktop._verified(values[:1])
    assert not desktop._verified([cookie(expires=time.time() - 1)])
    assert not desktop._verified([cookie(name="cf_clearance")])


def test_cancelled_capture_never_opens_browser(monkeypatch):
    launch = Mock()
    monkeypatch.setattr(desktop.subprocess, "Popen", launch)
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(ValueError, match="cancelled"):
        desktop.capture(cancelled)
    launch.assert_not_called()


@pytest.mark.parametrize("failure", [False, True, "socket"])
def test_capture_closes_owned_browser_before_install_and_cleans_up_errors(tmp_path, monkeypatch, failure):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "executable", lambda: tmp_path / "chrome.exe")
    process = Mock()
    monkeypatch.setattr(desktop.subprocess, "Popen", Mock(return_value=process))
    closed = []
    monkeypatch.setattr(desktop, "_stop", lambda p: closed.append(p))
    async def capture(*args):
        assert not closed
        if failure == "socket":
            raise desktop.WebSocketError("Do not expose raw browser errors")
        if failure:
            raise ValueError("Browser closed")
        return {"api_key": "public"}, {"user_agent": "test", "cookies": [cookie()]}
    monkeypatch.setattr(desktop, "_capture", capture)
    original_install = session.install
    def install(credentials):
        assert closed == [process]
        original_install(credentials)
    monkeypatch.setattr(session, "install", install)
    if failure:
        with pytest.raises(ValueError, match="Could not connect" if failure == "socket" else "Browser closed"):
            desktop.capture(threading.Event())
        assert not session.available()
    else:
        assert desktop.capture(threading.Event()) == {"api_key": "public"}
        assert session.available()
        # Refreshing the public header cache doesn't reopen a working session.
        assert desktop.capture(threading.Event()) == {"api_key": "public"}
        desktop.subprocess.Popen.assert_called_once()
    assert closed == [process]


class FakeProtocol:
    def __init__(self, cookies, resources=None, page_url=desktop.PAGE, frame_url=None):
        self.cookies = iter(cookies)
        self.calls = []
        self.resources = resources or []
        self.tree_count = 0
        self.page_url = page_url
        self.frame_url = frame_url or page_url

    async def call(self, method, params=None, target=None):
        self.calls.append((method, params, target))
        if method == "Browser.getVersion":
            return {"userAgent": "test"}
        if method == "Storage.getCookies":
            return {"cookies": next(self.cookies)}
        if method == "Target.getTargets":
            return {"targetInfos": [
                {"type": "page", "url": "https://maplescouter.com.evil.test/en/manual/input", "targetId": "unrelated"},
                {"type": "page", "url": self.page_url, "targetId": "own-page"},
            ]}
        if method == "Target.attachToTarget":
            return {"sessionId": "own-session"}
        if method == "Page.getResourceTree":
            self.tree_count += 1
            # The site token may be present before its client scripts load.
            return {"frameTree": {"frame": {"id": "frame", "url": self.frame_url},
                                  "resources": [] if self.tree_count == 1 else self.resources}}
        if method == "Page.getResourceContent":
            return {"content": '"api-key":"public";"https://api.maplescouter.com"'}
        return {}


@pytest.mark.parametrize("page_url,frame_url", [
    ("https://maplescouter.com/en/gms/manual/input", "https://maplescouter.com/en/gms/manual/input"),
    (desktop.PAGE + "#google_vignette", desktop.PAGE + "?mode=manual"),
    (desktop.SITE + "/en/input", desktop.PAGE),
    (desktop.SITE + "/en/manual/input", desktop.SITE + "/en/manual/input"),
    (desktop.PAGE, desktop.SITE + "/en/manual/input"),
    (desktop.SITE + "/en/manual/input#google_vignette", desktop.SITE + "/en/manual/input"),
    (desktop.SITE + "/en/manual/input?mode=manual", desktop.SITE + "/en/manual/input#input"),
])
def test_cold_profile_waits_for_human_session_then_loaded_configuration(page_url, frame_url):
    protocol = FakeProtocol([[], [cookie()], [cookie(), cookie(domain="unrelated.test")]], [
        {"url": "https://unrelated.test/_next/static/chunks/secret.js"},
        {"url": desktop.SITE + "/_next/static/chunks/8153-public.js"},
    ], page_url=page_url, frame_url=frame_url)
    config, credentials = run(desktop._read_session(protocol, False))
    assert config == {"api_key": "public"}
    assert len(credentials["cookies"]) == 1
    methods = [c[0] for c in protocol.calls]
    assert methods.index("Target.attachToTarget") > methods.index("Storage.getCookies") + 1
    assert methods.index("Page.enable") < methods.index("Page.getResourceTree")
    attach = next(params for method, params, _ in protocol.calls if method == "Target.attachToTarget")
    assert attach["targetId"] == "own-page"
    assert all("Runtime" not in method for method in methods)
    reads = [params["url"] for method, params, _ in protocol.calls if method == "Page.getResourceContent"]
    assert reads == [desktop.SITE + "/_next/static/chunks/8153-public.js"]


@pytest.mark.parametrize("url", [
    "https://maplescouter.com.evil.test/en/manual/input",
    "https://user@maplescouter.com/en/manual/input",
    "http://maplescouter.com/en/manual/input",
    desktop.SITE + ":444/en/manual/input",
    desktop.SITE + "/en/manual/results",
])
def test_configuration_ignores_frames_outside_supported_input_pages(url):
    protocol = FakeProtocol([], frame_url=url)
    assert run(desktop._configuration_from_page(protocol, "own-session")) is None
    assert [method for method, _, _ in protocol.calls] == ["Page.getResourceTree"]


def test_renewal_deletes_only_site_token_and_waits_for_new_session():
    old, fresh = cookie(value="old"), cookie(value="fresh")
    protocol = FakeProtocol([[old], [old], [], [fresh]], [
        {"url": desktop.SITE + "/_next/static/chunks/8153-public.js"},
    ])
    _, credentials = run(desktop._read_session(protocol, True))
    assert credentials["cookies"][0]["value"] == "fresh"
    deletes = [params for method, params, _ in protocol.calls if method == "Network.deleteCookies"]
    assert deletes == [{"name": "sc_tok", "domain": ".maplescouter.com", "path": "/"}]
    assert sum(method == "Page.reload" for method, _, _ in protocol.calls) == 1
    assert not any(method == "Storage.clearCookies" for method, _, _ in protocol.calls)


def test_protocol_cancellation_still_closes_browser():
    class Socket:
        def __init__(self):
            self.sent = []
        async def send_json(self, value):
            self.sent.append(value)
    ws = Socket()
    cancelled = threading.Event()
    cancelled.set()
    protocol = desktop.Protocol(ws, Mock(), cancelled, time.monotonic() + 10)
    with pytest.raises(ValueError, match="cancelled"):
        run(protocol.call("Storage.getCookies"))
    run(protocol.close())
    assert [m["method"] for m in ws.sent] == ["Browser.close"]


def test_config_and_verify_use_installed_browser_without_starting_webview(monkeypatch):
    capture = Mock(return_value={"api_key": "public"})
    monkeypatch.setattr(desktop, "capture", capture)
    launch = Mock()
    monkeypatch.setattr(browser, "_launch", launch)
    cancelled = threading.Event()
    assert browser.request("CONFIG", desktop.PAGE, {}, cancelled).json() == {"api_key": "public"}
    browser.verify(cancelled)
    assert capture.call_args_list[0].kwargs == {"renew": False}
    assert capture.call_args_list[1].kwargs == {"renew": True}
    launch.assert_not_called()
    assert not browser.status()


def test_free_profile_is_not_touched(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "_profile_processes", Mock(side_effect=AssertionError("must not look")))
    desktop._release_profile(tmp_path, "msedge.exe", threading.Event())
    (tmp_path / "lockfile").write_text("")  # A stale lockfile no browser holds.
    desktop._release_profile(tmp_path, "msedge.exe", threading.Event())


@pytest.mark.skipif(desktop.os.name != "nt", reason="Windows profile lock")
@pytest.mark.parametrize("closes", [True, False])
def test_browser_left_open_on_profile_is_closed_before_launch(tmp_path, monkeypatch, closes):
    held = {"open": True}
    monkeypatch.setattr(desktop, "_in_use", lambda profile: held["open"])
    monkeypatch.setattr(desktop, "_profile_processes", Mock(return_value=[4242]))
    killed = []
    def run(args, **kwargs):
        killed.append(args)
        held["open"] = not closes
    monkeypatch.setattr(desktop.subprocess, "run", run)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    clock = iter(range(0, 100))
    monkeypatch.setattr(desktop.time, "monotonic", lambda: next(clock))
    if closes:
        desktop._release_profile(tmp_path, "msedge.exe", threading.Event())
    else:
        with pytest.raises(ValueError, match="still open"):
            desktop._release_profile(tmp_path, "msedge.exe", threading.Event())
    desktop._profile_processes.assert_called_once_with(tmp_path, "msedge.exe")
    assert killed == [["taskkill", "/PID", "4242", "/T", "/F"]]


def test_only_the_browser_process_on_exactly_this_profile_is_matched():
    profile = r"C:\Program Files (x86)\hascone\Hascone-data\cache\scouter-signed-out-msedge"
    exe = r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"'
    processes = [
        # Hascone's own launch: subprocess quotes the argument because the path has spaces.
        (1, f'{exe} "--user-data-dir={profile}" --remote-debugging-port=5000 --new-window https://x'),
        (2, f'{exe} --user-data-dir={profile.upper()} --no-first-run'),  # Windows paths ignore case.
        (3, f'{exe} --type=renderer "--user-data-dir={profile}"'),  # A helper: dies with its browser.
        (4, f'{exe} "--user-data-dir={profile}2"'),  # A sibling profile whose name starts the same.
        (5, f'{exe} "--user-data-dir={profile}' + '\\Default"'),  # A different folder below it.
        (6, f'{exe} --profile-directory=Default'),  # The person's own Edge.
        (7, f'{exe} --user-data-dir={profile}'),  # Unquoted at the end of the line.
        # Edge's relaunch without a Windows compatibility layer quotes only the path.
        (8, f'{exe} --user-data-dir="{profile}" --edge-skip-compat-layer-relaunch https://x'),
        (9, f'{exe} --user-data-dir="{profile}2" --edge-skip-compat-layer-relaunch'),
    ]
    assert desktop._launched_on(profile, processes) == [1, 2, 7, 8]


def test_browser_never_inherits_a_windows_compatibility_layer(tmp_path, monkeypatch):
    # With the layer, Edge relaunches itself and the launched process exits at once.
    monkeypatch.setenv("__COMPAT_LAYER", "DetectorsAppHealth")
    monkeypatch.setenv("HASCONE_PROBE", "kept")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "executable", lambda: tmp_path / "msedge.exe")
    monkeypatch.setattr(desktop, "_release_profile", lambda *args: None)
    popen = Mock(return_value=Mock())
    monkeypatch.setattr(desktop.subprocess, "Popen", popen)
    monkeypatch.setattr(desktop, "_stop", lambda p: None)
    async def capture(*args):
        return {"api_key": "public"}, {"user_agent": "test", "cookies": [cookie()]}
    monkeypatch.setattr(desktop, "_capture", capture)
    desktop.capture(threading.Event(), renew=True)
    env = popen.call_args.kwargs["env"]
    assert not any(key.upper() == "__COMPAT_LAYER" for key in env)
    assert env["HASCONE_PROBE"] == "kept"


def test_retired_signed_in_profiles_are_deleted_once_and_new_profile_used(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "executable", lambda: tmp_path / "msedge.exe")
    retired = [tmp_path / "cache" / ("scouter-browser-" + stem) for stem in ("msedge", "chrome")]
    for old in retired:
        (old / "Profile 1").mkdir(parents=True)
        (old / "Profile 1" / "Preferences").write_text("{}")
    released = []
    monkeypatch.setattr(desktop, "_release_profile", lambda profile, name, c: released.append((profile, name)))
    popen = Mock(return_value=Mock())
    monkeypatch.setattr(desktop.subprocess, "Popen", popen)
    monkeypatch.setattr(desktop, "_stop", lambda p: None)
    async def capture(*args):
        return {"api_key": "public"}, {"user_agent": "test", "cookies": [cookie()]}
    monkeypatch.setattr(desktop, "_capture", capture)
    desktop.capture(threading.Event())
    new = (tmp_path / "cache" / "scouter-signed-out-msedge").resolve()
    # Both browsers' old profiles go, whichever browser verifies now.
    assert not any(old.exists() for old in retired)
    assert new.is_dir()
    assert released == [(retired[0].resolve(), "msedge.exe"), (retired[1].resolve(), "chrome.exe"),
                        (new, "msedge.exe")]
    assert f"--user-data-dir={new}" in popen.call_args[0][0]
    # Nothing left to retire: a later verification only checks the profile in use.
    released.clear()
    desktop.capture(threading.Event(), renew=True)
    assert released == [(new, "msedge.exe")]


def test_retired_profile_still_open_never_blocks_verification(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    old = tmp_path / "cache" / "scouter-browser-msedge"
    old.mkdir(parents=True)
    def release(profile, name, cancelled):
        if profile == old.resolve():
            raise ValueError(desktop.STILL_OPEN)
    monkeypatch.setattr(desktop, "_release_profile", release)
    desktop._retire(threading.Event())
    assert old.is_dir()  # Kept for the next verification to retry.
    cancelled = threading.Event()
    def cancel(profile, name, c):
        cancelled.set()
        raise ValueError("Calculation cancelled")
    monkeypatch.setattr(desktop, "_release_profile", cancel)
    with pytest.raises(ValueError, match="cancelled"):
        desktop._retire(cancelled)


@pytest.mark.parametrize("held", [True, False])
def test_launch_handed_to_open_window_is_not_reported_as_closed(tmp_path, monkeypatch, held):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(desktop, "executable", lambda: tmp_path / "msedge.exe")
    monkeypatch.setattr(desktop, "_release_profile", lambda *args: None)
    process = Mock()
    process.poll.return_value = 0
    monkeypatch.setattr(desktop.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(desktop, "_stop", lambda p: None)
    # Held: the launch went to a window still open on the profile. Free: the person closed the browser.
    monkeypatch.setattr(desktop, "_in_use", lambda profile: held)
    async def capture(*args):
        desktop._check(threading.Event(), process)
    monkeypatch.setattr(desktop, "_capture", capture)
    with pytest.raises(ValueError, match="still open" if held else "browser was closed"):
        desktop.capture(threading.Event())
