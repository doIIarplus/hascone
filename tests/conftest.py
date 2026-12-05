import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]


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
