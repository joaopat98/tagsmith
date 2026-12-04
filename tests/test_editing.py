import sqlite3
import subprocess

import mutagen
import pytest

from conftest import plan_for, post, track_for
from tagsmith.app import create_app


@pytest.mark.parametrize("extension", ["mp3", "flac", "ogg", "opus", "m4a", "m4b", "wv"])
def test_write_read_preserve_and_byte_exact_undo(setup, extension):
    app, client, music, data = setup
    name = f"tone.{extension}"
    path = music / name
    original = path.read_bytes()
    def decoded_audio():
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s16le", "-"], check=True, capture_output=True).stdout
    original_audio = decoded_audio()
    track = track_for(client, name)
    changes = {"title": ["New title — 日本語"], "artist": ["One", "Two"], "tracknumber": ["3/12"], "discnumber": ["1/2"], "composer": ["Composer"], "albumartist": ["The ensemble"], "date": ["2025-02-01"], "genre": []}
    plan = plan_for(client, track, changes)
    assert plan["files"][0]["before"]["title"] == ["Original title"]
    assert path.read_bytes() == original  # review does not modify any music
    saved = post(client, "/api/apply", {"token": plan["token"]})
    assert saved.status_code == 200, saved.json
    audio = mutagen.File(path, easy=True)
    ape_keys = {"date": "Year", "tracknumber": "Track", "discnumber": "Disc", "albumartist": "Album Artist"}
    for key, values in changes.items():
        stored_key = ape_keys.get(key, key) if extension == "wv" else key
        assert list(audio.get(stored_key, [])) == values
    assert list(audio["album"]) == ["Untouched album"]
    assert path.read_bytes() != original
    assert decoded_audio() == original_audio  # tag writes must not alter decoded audio samples
    assert post(client, "/api/apply", {"token": plan["token"]}).status_code == 409
    assert client.get("/api/history").json["jobs"][0]["status"] == "saved"
    restored = post(client, "/api/undo", {"id": saved.json["id"]})
    assert restored.status_code == 200, restored.json
    assert path.read_bytes() == original
    assert client.get("/api/history").json["jobs"][0]["status"] == "undone"


def test_stale_preview_and_undo_do_not_overwrite_newer_edits(setup):
    app, client, music, data = setup
    track = track_for(client, "tone.flac")
    plan = plan_for(client, track, {"title": ["First edit"]})
    external = mutagen.File(music / track["path"], easy=True)
    external["title"] = ["External edit"]
    external.save()
    response = post(client, "/api/apply", {"token": plan["token"]})
    assert response.status_code == 409
    assert mutagen.File(music / track["path"], easy=True)["title"] == ["External edit"]
    track = track_for(client, "tone.flac")
    plan = plan_for(client, track, {"title": ["Second edit"]})
    saved = post(client, "/api/apply", {"token": plan["token"]})
    external = mutagen.File(music / track["path"], easy=True)
    external["title"] = ["Newer external edit"]
    external.save()
    assert post(client, "/api/undo", {"id": saved.json["id"]}).status_code == 409
    assert mutagen.File(music / track["path"], easy=True)["title"] == ["Newer external edit"]
    assert post(client, "/api/preview", {"edits": [{"path": track["path"], "revision": track["revision"], "changes": {"title": ["Stale edit"]}}]}).status_code == 409


def test_bulk_failure_restores_all_attempted_files(setup, monkeypatch):
    app, client, music, data = setup
    tracks = client.get("/api/browse").json["tracks"][:3]
    originals = {t["path"]: (music / t["path"]).read_bytes() for t in tracks}
    plan = post(client, "/api/preview", {"edits": [{"path": t["path"], "revision": t["revision"], "changes": {"album": ["Bulk edit"]}} for t in tracks]})
    write = app.extensions["library"].write
    calls = []

    def failing_write(path, changes):
        calls.append(path)
        write(path, changes)
        if len(calls) == 2:
            raise OSError("Simulated mid-batch failure")

    monkeypatch.setattr(app.extensions["library"], "write", failing_write)
    response = post(client, "/api/apply", {"token": plan.json["token"]})
    assert response.status_code == 409
    for path, original in originals.items():
        assert (music / path).read_bytes() == original
    assert client.get("/api/history").json["jobs"][0]["status"] == "failed"


def test_history_and_undo_survive_restart(setup):
    app, client, music, data = setup
    track = track_for(client, "tone.mp3")
    original = (music / "tone.mp3").read_bytes()
    plan = plan_for(client, track, {"title": ["Persistent edit"]})
    saved = post(client, "/api/apply", {"token": plan["token"]})
    restarted = create_app(music, data).test_client()
    assert restarted.get("/api/history").json["jobs"][0]["id"] == saved.json["id"]
    assert post(restarted, "/api/undo", {"id": saved.json["id"]}).status_code == 200
    assert (music / "tone.mp3").read_bytes() == original


def test_embedded_art_and_unrelated_frames_are_preserved(setup):
    from mutagen.id3 import APIC, TXXX
    from mutagen.mp3 import MP3
    app, client, music, data = setup
    path = music / "tone.mp3"
    raw = MP3(path)
    raw.tags.add(APIC(mime="image/png", type=3, desc="cover", data=b"example-cover-bytes"))
    raw.tags.add(TXXX(desc="PRIVATE_CUSTOM_FIELD", text=["keep this"]))
    raw.save()
    plan = plan_for(client, track_for(client, "tone.mp3"), {"title": ["Changed"]})
    assert post(client, "/api/apply", {"token": plan["token"]}).status_code == 200
    raw = MP3(path)
    assert raw.tags.getall("APIC")[0].data == b"example-cover-bytes"
    assert raw.tags.getall("TXXX")[0].text == ["keep this"]


@pytest.mark.parametrize("changes", [{"unknown": ["bad"]}, {"title": "bad"}, {"title": [5]}, {"title": ["bad\x00value"]}, {"tracknumber": ["0"]}, {"tracknumber": ["4/2"]}, {"discnumber": ["1", "2"]}, {}])
def test_invalid_tag_changes_rejected(setup, changes):
    app, client, music, data = setup
    track = track_for(client, "tone.mp3")
    original = (music / "tone.mp3").read_bytes()
    response = post(client, "/api/preview", {"edits": [{"path": track["path"], "revision": track["revision"], "changes": changes}]})
    assert response.status_code == 400
    assert (music / "tone.mp3").read_bytes() == original


def test_corrupt_file_is_visible_without_breaking_folder(setup):
    app, client, music, data = setup
    (music / "broken.mp3").write_bytes(b"not audio")
    response = client.get("/api/browse")
    assert response.status_code == 200
    bad = next(t for t in response.json["tracks"] if t["name"] == "broken.mp3")
    assert "error" in bad
    assert len(response.json["tracks"]) == 8


def test_interrupted_job_is_reported_on_restart(setup):
    app, client, music, data = setup
    with sqlite3.connect(data / "journal.sqlite3") as db:
        db.execute("INSERT INTO jobs VALUES ('interrupted-test', 0, 'saving', '[]', NULL)")
    restarted = create_app(music, data).test_client()
    interrupted = next(j for j in restarted.get("/api/history").json["jobs"] if j["id"] == "interrupted-test")
    assert interrupted["status"] == "interrupted"
    assert "Backups retained" in interrupted["error"]


def test_failed_backup_never_starts_writing(setup, monkeypatch):
    import tagsmith.store
    app, client, music, data = setup
    track = track_for(client, "tone.flac")
    original = (music / track["path"]).read_bytes()
    plan = plan_for(client, track, {"title": ["Never saved"]})

    def fail_copy(*args, **kwargs):
        raise OSError("Disk write failure")

    monkeypatch.setattr(tagsmith.store.shutil, "copy2", fail_copy)
    assert post(client, "/api/apply", {"token": plan["token"]}).status_code == 500
    assert (music / track["path"]).read_bytes() == original
    assert client.get("/api/history").json["jobs"] == []
