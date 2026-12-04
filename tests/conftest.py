import shutil
import subprocess

import mutagen
import pytest

from tagsmith.app import create_app


@pytest.fixture(scope="session")
def audio_samples(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.fail("FFmpeg is required for audio integration tests; install it before running pytest")
    directory = tmp_path_factory.mktemp("samples")
    for extension in ("mp3", "flac", "ogg", "opus", "m4a", "m4b", "wv"):
        path = directory / f"tone.{extension}"
        command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2"]
        if extension in ("m4a", "m4b"):
            command += ["-c:a", "aac"]
        subprocess.run([*command, str(path)], check=True, capture_output=True)
        audio = mutagen.File(path, easy=True)
        for key, values in {"title": ["Original title"], "artist": ["Original artist"], "album": ["Untouched album"], "genre": ["Jazz"]}.items():
            audio[key] = values
        audio.save()
    return directory


@pytest.fixture
def setup(tmp_path, audio_samples):
    music = tmp_path / "music"
    music.mkdir()
    data = tmp_path / "data"
    for file in audio_samples.iterdir():
        shutil.copy2(file, music / file.name)
    app = create_app(music, data)
    app.config["TESTING"] = True
    return app, app.test_client(), music, data


def post(client, route, payload):
    return client.post(route, json=payload, headers={"X-Tagsmith-Request": "1"})


def track_for(client, name):
    return next(t for t in client.get("/api/browse").json["tracks"] if t["name"] == name)


def plan_for(client, track, changes):
    response = post(client, "/api/preview", {"edits": [{"path": track["path"], "revision": track["revision"], "changes": changes}]})
    assert response.status_code == 200, response.json
    return response.json
