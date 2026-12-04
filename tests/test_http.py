import pytest

from conftest import post
from tagsmith.app import create_app


@pytest.mark.parametrize("route", ["/api/browse?path=../", "/api/audio?path=../secret.mp3", "/api/cover?path=../secret.mp3", "/api/audio?path=folder\\file.mp3"])
def test_paths_cannot_escape_music_directory(setup, route):
    app, client, music, data = setup
    (music.parent / "secret.mp3").write_bytes(b"private")
    assert client.get(route).status_code == 400


def test_symlink_escape_rejected(setup):
    app, client, music, data = setup
    outside = music.parent / "outside"
    outside.mkdir()
    (outside / "secret.mp3").write_bytes(b"private")
    try:
        (music / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create symlinks")
    assert client.get("/api/audio?path=link/secret.mp3").status_code == 400
    assert not any(f["name"] == "link" for f in client.get("/api/browse").json["folders"])


def test_browser_request_protection(setup):
    app, client, music, data = setup
    assert client.post("/api/apply", json={"token": "test"}).status_code == 400
    assert client.post("/api/apply", json={}, headers={"X-Tagsmith-Request": "1", "Origin": "https://evil.example"}).status_code == 400
    assert client.post("/api/apply", data="{}", headers={"X-Tagsmith-Request": "1"}).status_code == 400
    response = client.options("/api/apply", headers={"Origin": "https://evil.example", "Access-Control-Request-Headers": "X-Tagsmith-Request"})
    assert "Access-Control-Allow-Origin" not in response.headers
    assert post(client, "/api/preview", []).status_code == 400


def test_audio_range_requests_and_headers(setup):
    app, client, music, data = setup
    response = client.get("/api/audio?path=tone.flac", headers={"Range": "bytes=0-9"})
    assert response.status_code == 206
    assert response.data == (music / "tone.flac").read_bytes()[:10]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_browse_pagination_and_bad_inputs(setup):
    app, client, music, data = setup
    response = client.get("/api/browse?offset=2&limit=2")
    assert response.status_code == 200
    assert response.json["path"] == ""
    assert len(response.json["tracks"]) == 2
    assert response.json["total"] == 7
    for query in ("limit=999", "offset=-1", "offset=word", "limit=0"):
        assert client.get(f"/api/browse?{query}").status_code == 400
    assert client.get("/api/audio?path=missing.mp3").status_code == 404
    assert client.get("/api/browse?path=tone.mp3").status_code == 400


def test_data_directory_cannot_overlap_library(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    with pytest.raises(ValueError):
        create_app(music, music / "data")
    with pytest.raises(ValueError):
        create_app(music, tmp_path)


def test_page_and_static_assets_are_served(setup):
    app, client, music, data = setup
    assert b"Tagsmith" in client.get("/").data
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/api/health").json["status"] == "ok"


def test_lazy_folder_listing_skips_audio_and_hides_nonfolders(setup, monkeypatch):
    app, client, music, data = setup
    (music / "Artist").mkdir()
    (music / "Artist" / "Album").mkdir()
    (music / ".hidden").mkdir()
    def unexpected_audio_read(*args):
        raise AssertionError("Expanding a tree branch must not read audio metadata")
    monkeypatch.setattr(app.extensions["library"], "read", unexpected_audio_read)
    assert client.get("/api/folders").json == {"path": "", "folders": [{"name": "Artist", "path": "Artist"}]}
    assert client.get("/api/folders?path=Artist").json["folders"] == [{"name": "Album", "path": "Artist/Album"}]
    assert client.get("/api/folders?path=..").status_code == 400
    assert client.get("/api/folders?path=tone.mp3").status_code == 400
