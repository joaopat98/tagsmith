import base64
import io
import subprocess

import pytest
from PIL import Image

from conftest import post, track_for


def image_bytes(format="PNG"):
    output = io.BytesIO()
    Image.new("RGB", (40, 30), (40, 130, 90)).save(output, format=format)
    return output.getvalue()


def preview_artwork(client, track, asset):
    response = post(client, "/api/preview", {"edits": [{"path": track["path"], "revision": track["revision"], "changes": {}, "artwork": asset}]})
    assert response.status_code == 200, response.json
    return response.json


@pytest.mark.parametrize("extension", ["mp3", "flac", "ogg", "opus", "m4a", "m4b", "wv"])
@pytest.mark.parametrize("format", ["PNG", "JPEG"])
def test_artwork_replace_remove_and_exact_undo(setup, extension, format):
    app, client, music, data = setup
    path = music / f"tone.{extension}"
    original = path.read_bytes()
    decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-"], check=True, capture_output=True).stdout
    picture = image_bytes(format)
    upload = post(client, "/api/artwork", {"data": base64.b64encode(picture).decode()})
    assert upload.status_code == 200, upload.json
    assert (upload.json["width"], upload.json["height"]) == (40, 30)
    assert client.get(upload.json["url"]).data == picture
    plan = preview_artwork(client, track_for(client, path.name), upload.json["id"])
    assert path.read_bytes() == original
    saved = post(client, "/api/apply", {"token": plan["token"]})
    assert saved.status_code == 200, saved.json
    assert client.get(f"/api/cover?path={path.name}").data == picture
    assert app.extensions["library"].read(path)["tags"]["title"] == ["Original title"]
    assert subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-"], check=True, capture_output=True).stdout == decoded
    assert client.get("/api/history").json["jobs"][0]["files"][0]["artwork_changed"] is True
    with_artwork = path.read_bytes()
    removal = preview_artwork(client, track_for(client, path.name), None)
    removed = post(client, "/api/apply", {"token": removal["token"]})
    assert removed.status_code == 200, removed.json
    assert client.get(f"/api/cover?path={path.name}").status_code == 404
    assert post(client, "/api/undo", {"id": removed.json["id"]}).status_code == 200
    assert path.read_bytes() == with_artwork


def test_artwork_undo_restores_original_and_folder_cover_is_untouched(setup):
    app, client, music, data = setup
    path = music / "tone.flac"
    original = path.read_bytes()
    folder_cover = image_bytes()
    (music / "cover.png").write_bytes(folder_cover)
    upload = post(client, "/api/artwork", {"data": base64.b64encode(image_bytes("JPEG")).decode()})
    plan = preview_artwork(client, track_for(client, path.name), upload.json["id"])
    saved = post(client, "/api/apply", {"token": plan["token"]})
    assert post(client, "/api/undo", {"id": saved.json["id"]}).status_code == 200
    assert path.read_bytes() == original
    assert (music / "cover.png").read_bytes() == folder_cover
    assert client.get("/api/cover?path=tone.flac").data == folder_cover


@pytest.mark.parametrize("encoded", [None, "not base64!", base64.b64encode(b"not an image").decode(), base64.b64encode(b"<svg></svg>").decode()])
def test_invalid_artwork_rejected(setup, encoded):
    app, client, music, data = setup
    assert post(client, "/api/artwork", {"data": encoded}).status_code == 400


def test_artwork_reference_validation_and_upload_protection(setup):
    app, client, music, data = setup
    assert client.get("/api/artwork/not-an-id").status_code == 400
    assert client.get("/api/artwork/" + "0" * 32).status_code == 404
    assert client.post("/api/artwork", json={"data": ""}).status_code == 400
    response = post(client, "/api/preview", {"edits": [{"path": "tone.mp3", "revision": track_for(client, "tone.mp3")["revision"], "changes": {}, "artwork": "../../private"}]})
    assert response.status_code == 400
