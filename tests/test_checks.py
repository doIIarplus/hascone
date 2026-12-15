import pytest
from test_app import ID, client  # noqa: F401  (client is a fixture)

from scouter import checks, profiles

RECORD = {"id": "base", "input": {}, "damage": {}}


@pytest.fixture
def saved(client):
    profiles.write(ID, {"version": 2, "scanned": {}, "inputs": {}, "scan": None, "history": [RECORD],
                        "revision": 0})


def parse(request, info=None):
    return "base", request


def test_settings_are_kept_once_they_score(saved):
    assert checks.suggest(ID, {"n": 1}, "tab", parse, lambda info, record, s: {"scored": s}) == {"scored": {"n": 1}}
    assert profiles.load(ID)["tab"] == {"n": 1}


def test_a_rejected_request_keeps_the_previous_settings(saved):
    checks.suggest(ID, {"n": 1}, "tab", parse, lambda *_: {})

    def fail(*_):
        raise ValueError("no")

    with pytest.raises(ValueError):
        checks.suggest(ID, {"n": 2}, "tab", parse, fail)
    assert profiles.load(ID)["tab"] == {"n": 1}


def test_an_older_request_finishing_last_does_not_overwrite_newer_settings(saved):
    # The older request is still scoring when a newer one arrives and finishes.
    def slow(*_):
        checks.suggest(ID, {"n": "new"}, "tab", parse, lambda *_: {})
        return {}

    checks.suggest(ID, {"n": "old"}, "tab", parse, slow)
    assert profiles.load(ID)["tab"] == {"n": "new"}


def test_record_needs_a_finished_calculation():
    assert checks.record({"history": [RECORD]}, "base") is RECORD
    for history in ([], [{"id": "base", "input": {}}]):
        with pytest.raises(ValueError, match="saved calculation"):
            checks.record({"history": history}, "base")


def test_settings_that_are_only_being_looked_at_are_scored_but_not_kept(saved):
    checks.suggest(ID, {"n": 1}, "tab", parse, lambda *_: {})
    seen = checks.suggest(ID, {"n": 2, "save": False}, "tab", parse, lambda info, record, s: {"scored": s})
    assert seen == {"scored": {"n": 2}} and profiles.load(ID)["tab"] == {"n": 1}
    checks.suggest(ID, {"n": 3, "save": True}, "tab", parse, lambda *_: {})
    assert profiles.load(ID)["tab"] == {"n": 3}
    with pytest.raises(ValueError, match="true or false"):
        checks.suggest(ID, {"n": 4, "save": "no"}, "tab", parse, lambda *_: {})
