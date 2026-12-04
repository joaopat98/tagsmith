import pytest


def test_search_finds_unexpanded_descendants_with_case_insensitive_paths(setup, monkeypatch):
    app, client, music, data = setup
    (music / "Artist" / "Album" / "Bonus Disc").mkdir(parents=True)
    (music / "Different artist" / "Unrelated").mkdir(parents=True)
    def no_audio(*args):
        raise AssertionError("Folder search must not open audio metadata")
    monkeypatch.setattr(app.extensions["library"], "read", no_audio)
    # No browse or directory expansion requests precede the search.
    response = client.get("/api/folders/search?q=bOnUs")
    assert response.status_code == 200
    assert response.json["folders"] == [{"name": "Bonus Disc", "path": "Artist/Album/Bonus Disc"}]
    assert response.json["total"] == 1
    assert client.get("/api/folders/search?q=artist%2Falbum").json["total"] == 2


def test_search_excludes_hidden_directories_and_symlink_targets(setup):
    app, client, music, data = setup
    (music / ".hidden" / "Secret album").mkdir(parents=True)
    (music / "Artist" / ".hidden album").mkdir(parents=True)
    assert client.get("/api/folders/search?q=hidden").json["folders"] == []
    outside = music.parent / "outside"
    (outside / "Linked album").mkdir(parents=True)
    try:
        (music / "Linked artist").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create symlinks")
    assert client.get("/api/folders/search?q=Linked&refresh=1").json["folders"] == []


def test_search_cache_can_be_refreshed_after_new_folders_are_created(setup):
    app, client, music, data = setup
    assert client.get("/api/folders/search?q=New album").json["total"] == 0
    (music / "Artist" / "New album").mkdir(parents=True)
    assert client.get("/api/folders/search?q=New album").json["total"] == 0
    assert client.get("/api/folders/search?q=New album&refresh=1").json["folders"] == [{"name": "New album", "path": "Artist/New album"}]


def test_search_caps_results_but_reports_the_complete_match_count(setup):
    app, client, music, data = setup
    for index in range(205):
        (music / f"Album {index:03}").mkdir()
    response = client.get("/api/folders/search?q=album").json
    assert len(response["folders"]) == response["limit"] == 200
    assert response["total"] == 205
    assert response["folders"][0]["path"] == "Album 000"


@pytest.mark.parametrize("query", ["", "   ", "x" * 201, "bad%00query"])
def test_invalid_search_queries_are_rejected(setup, query):
    app, client, music, data = setup
    assert client.get("/api/folders/search?q=" + query).status_code == 400
