import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_app import BASE, ID, client, get  # noqa: F401

import app
import hover_queue
from flaming import characters
from scouter import profiles, service

windows = pytest.mark.skipif(os.name != "nt", reason="Windows file attributes and sharing")


def remove(client, identifier=ID):
    return client.delete(f"/api/characters/{identifier}", base_url=BASE,
                         headers={"X-Hascone-Token": app.TOKEN})


def test_delete_removes_only_selected_character_and_saved_data(client, tmp_path, monkeypatch):
    monkeypatch.setattr(characters, "ORDER_PATH", tmp_path / "order.json")
    monkeypatch.setattr(service, "_job", {"active": False})
    monkeypatch.setattr(hover_queue, "_state", {})
    other = "b" * 32
    characters.write({"id": other, "name": "Other", "class": "Shadower", "equipment": {}})
    characters.save_order([ID, other])
    profiles.write(ID, profiles.load(ID))
    characters.portrait_path(ID).write_bytes(b"portrait")
    folder = characters.PROFILE_DIR / ID
    folder.mkdir()
    (folder / "hat.png").write_bytes(b"scan")
    assert remove(client).status_code == 200
    assert not folder.exists()
    assert not characters.portrait_path(ID).exists()
    assert not (profiles.DIRECTORY / f"{ID}.json").exists()
    assert get(client, "/api/characters").json["default_character"] == other
    assert characters._saved_order() == [other]
    assert characters.load(other)["name"] == "Other"
    assert remove(client, other).status_code == 200
    assert get(client, "/api/characters").json["default_character"] is None
    assert characters._saved_order() == []


@pytest.fixture
def saved(client, tmp_path, monkeypatch):
    """The example character with a scan folder, portrait and Scouter profile."""
    monkeypatch.setattr(characters, "ORDER_PATH", tmp_path / "order.json")
    monkeypatch.setattr(service, "_job", {"active": False})
    monkeypatch.setattr(hover_queue, "_state", {})
    profiles.write(ID, profiles.load(ID))
    characters.portrait_path(ID).write_bytes(b"portrait")
    folder = characters.PROFILE_DIR / ID
    folder.mkdir()
    (folder / "hat.png").write_bytes(b"scan")
    files = [folder, folder / "hat.png", characters.portrait_path(ID), profiles.DIRECTORY / f"{ID}.json",
             characters.PROFILE_DIR / f"{ID}.json"]
    yield files
    for path in files:
        if path.exists():
            path.chmod(stat.S_IRWXU)


def trash():
    return characters.PROFILE_DIR.parent / ".deleted"


@windows
def test_delete_removes_read_only_files_and_folders(client, saved):
    subprocess.run(["attrib", "+R", str(saved[0])], check=True)
    for path in saved[1:]:
        path.chmod(stat.S_IREAD)
    assert remove(client).status_code == 200
    assert not any(path.exists() for path in saved)
    assert list(trash().iterdir()) == []


@windows
@pytest.mark.parametrize("held", [1, 2], ids=["scan", "portrait"])
def test_delete_of_file_in_use_keeps_character_whole(client, saved, held):
    with open(saved[held], "rb"):
        response = remove(client)
    assert response.status_code == 409
    assert "Close any program" in response.json["error"]
    assert all(path.exists() for path in saved)
    assert characters.load(ID)["name"] == "Example"
    assert list(trash().iterdir()) == []


def test_delete_clears_leftovers_from_earlier_deletes(client, saved):
    leftover = trash() / ("c" * 32 + "-0000")
    leftover.mkdir(parents=True)
    (leftover / "hat.png").write_bytes(b"scan")
    assert remove(client).status_code == 200
    assert list(trash().iterdir()) == []


def test_files_that_cannot_be_moved_back_are_kept_out_of_the_trash(client, saved, monkeypatch):
    # The Scouter profile cannot be moved aside, and the scan folder then cannot be moved back.
    real = os.replace
    folder, scouter = saved[0], saved[3]

    def replace(src, dst):
        if os.fspath(src) == os.fspath(scouter) or os.fspath(dst) == os.fspath(folder):
            raise PermissionError(13, "in use", os.fspath(src))
        return real(src, dst)

    monkeypatch.setattr(app.os, "replace", replace)
    response = remove(client)
    assert response.status_code == 409 and "could not be moved back" in response.json["error"]
    # Everything else is back; the scan folder waits in a marked trash folder.
    assert characters.load(ID)["name"] == "Example" and scouter.exists()
    (aside,) = trash().iterdir()
    assert (aside / "scans" / "hat.png").read_bytes() == b"scan"
    assert str(folder) in (aside / app.KEEP_MARKER).read_text(encoding="utf-8")
    # A later delete of another character empties the trash but never that folder.
    monkeypatch.setattr(app.os, "replace", real)
    other = "b" * 32
    characters.write({"id": other, "name": "Other", "class": "Shadower", "equipment": {}})
    assert remove(client, other).status_code == 200
    assert (aside / "scans" / "hat.png").exists()


def test_stuck_files_are_kept_even_when_their_note_cannot_be_written(client, saved, monkeypatch):
    # The marker is written before anything moves, so a failed write of the details afterwards changes nothing.
    real_replace, real_write = os.replace, Path.write_text
    folder, scouter = saved[0], saved[3]
    writes = []

    def replace(src, dst):
        if os.fspath(src) == os.fspath(scouter) or os.fspath(dst) == os.fspath(folder):
            raise PermissionError(13, "in use", os.fspath(src))
        return real_replace(src, dst)

    def write_text(self, *args, **kwargs):
        if self.name == app.KEEP_MARKER:
            writes.append(self)
            if len(writes) > 1:
                raise OSError(28, "No space left on device")
        return real_write(self, *args, **kwargs)

    monkeypatch.setattr(app.os, "replace", replace)
    monkeypatch.setattr(Path, "write_text", write_text)
    assert remove(client).status_code == 409
    (aside,) = trash().iterdir()
    assert (aside / app.KEEP_MARKER).exists() and (aside / "scans" / "hat.png").exists()
    monkeypatch.setattr(app.os, "replace", real_replace)
    monkeypatch.setattr(Path, "write_text", real_write)
    other = "b" * 32
    characters.write({"id": other, "name": "Other", "class": "Shadower", "equipment": {}})
    assert remove(client, other).status_code == 200
    assert (aside / "scans" / "hat.png").exists()


def test_a_delete_that_cannot_be_marked_changes_nothing(client, saved, monkeypatch):
    def write_text(self, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", write_text)
    response = remove(client)
    assert response.status_code == 409 and "Nothing was changed" in response.json["error"]
    assert all(path.exists() for path in saved)
    assert list(trash().iterdir()) == []


@pytest.mark.parametrize("busy", ["capture", "ocr", "scouter"])
def test_cannot_delete_during_processing(client, monkeypatch, busy):
    monkeypatch.setattr(hover_queue, "_state", {ID: {"pending": ["overview"] if busy == "ocr" else [], "done": [], "failed": {}}})
    monkeypatch.setattr(service, "_job", {"active": busy == "scouter", "profile": ID})
    monkeypatch.setattr(app, "job", {"active": busy == "capture"})
    assert remove(client).status_code == 409
    assert characters.load(ID)["name"] == "Example"


def test_delete_requires_token_and_existing_identifier(client):
    assert client.delete(f"/api/characters/{ID}", base_url=BASE).status_code == 403
    assert remove(client, "not-a-character").status_code == 400
    assert remove(client, "d" * 32).status_code == 400
    assert characters.load(ID)["name"] == "Example"


def test_delete_one_scouter_calculation(client, monkeypatch):
    monkeypatch.setattr(service, "_job", {"active": False})
    data = profiles.load(ID)
    data["history"] = [{"id": "old", "created": "2026-09-01T00:00:00Z", "simulations": [{"id": "s"}]},
                       {"id": "new", "created": "2026-09-02T00:00:00Z"}]
    profiles.write(ID, data)
    path = f"/api/scouter/characters/{ID}/history/"
    headers = {"X-Hascone-Token": app.TOKEN}
    assert client.delete(path + "old", base_url=BASE).status_code == 403
    assert client.delete(path + "old", base_url=BASE, headers=headers).status_code == 200
    assert [r["id"] for r in profiles.load(ID)["history"]] == ["new"]
    assert client.delete(path + "old", base_url=BASE, headers=headers).status_code == 400
    # A running calculation, simulation or comparison may still read saved results.
    monkeypatch.setattr(service, "_job", {"active": True})
    assert client.delete(path + "new", base_url=BASE, headers=headers).status_code == 400
    assert [r["id"] for r in profiles.load(ID)["history"]] == ["new"]
