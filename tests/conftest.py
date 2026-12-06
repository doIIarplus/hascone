import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
# Importing app changes into its data folder, the repo by default: that is the player's real data. A test that
# imports app inside its body would land there for the rest of the test, so app's data folder is a scratch one
# (set before anything imports app; it overrides a HASCONE_DATA_DIR from the shell too).
_DATA = tempfile.mkdtemp(prefix="hascone-tests-")
os.environ["HASCONE_DATA_DIR"] = _DATA


@atexit.register
def _remove_scratch_data():
    os.chdir(ROOT)  # Windows cannot remove the folder the process is in.
    shutil.rmtree(_DATA, ignore_errors=True)


@pytest.fixture(autouse=True)
def _own_data_folder(tmp_path, monkeypatch):
    """Every test runs in its own empty folder. User data paths are relative ("configs/..."), and the app's
    folder is the player's real, unbacked-up data: a test that forgets to point one elsewhere must not touch it."""
    monkeypatch.chdir(tmp_path)


class InlineThread:
    """Stands in for threading.Thread: runs the target at start(), on the calling thread."""

    def __init__(self, target, args, **_):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def inline(monkeypatch):
    """Scouter background jobs run inline, starting from an idle job."""
    from scouter import service

    monkeypatch.setattr(service.threading, "Thread", InlineThread)
    monkeypatch.setattr(service, "_job", {"active": False})
