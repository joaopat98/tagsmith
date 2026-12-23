import time
from pathlib import Path

import pytest

from conftest import post
from tagsmith.app import create_app
from tagsmith.fileops import checksum


def wait(app, operation):
    assert operation.status_code == 202, operation.json
    manager = app.extensions['files']
    for _ in range(300):
        value = manager.get('operation', operation.json['id'])
        if value['status'] != 'running':
            return value
        time.sleep(.01)
    pytest.fail('Operation did not finish')


def trash(app, client, paths):
    plan = post(client, '/api/files/delete-preview', {'paths': paths})
    assert plan.status_code == 200, plan.json
    operation = wait(app, post(client, '/api/files/delete', {'token': plan.json['token']}))
    return operation


def upload(client, path='New album/track.flac', payload=b'uploaded file'):
    result = post(client, '/api/files/uploads', {'path': '', 'files': [{'path': path, 'size': len(payload)}]})
    assert result.status_code == 200, result.json
    upload_id = result.json['id']
    response = client.post(f'/api/files/uploads/{upload_id}/0?offset=0', data=payload,
                           headers={'X-Tagsmith-Request': '1', 'Content-Type': 'application/octet-stream'})
    assert response.status_code == 200, response.json
    return upload_id


def test_folder_upload_no_overwrite_and_chunk_order(setup):
    app, client, music, data = setup
    upload_id = upload(client)
    assert not (music / 'New album').exists()
    bad = client.post(f'/api/files/uploads/{upload_id}/0?offset=0', data=b'repeat',
                      headers={'X-Tagsmith-Request': '1', 'Content-Type': 'application/octet-stream'})
    assert bad.status_code == 409
    operation = wait(app, post(client, f'/api/files/uploads/{upload_id}/finish', {}))
    assert operation['status'] == 'complete', operation
    assert (music / 'New album/track.flac').read_bytes() == b'uploaded file'
    assert not (data / 'uploads' / upload_id).exists()
    again = post(client, '/api/files/uploads', {'files': [{'path': 'New album/track.flac', 'size': 1}]})
    assert again.status_code == 409
    assert (music / 'New album/track.flac').read_bytes() == b'uploaded file'


def test_file_management_lists_non_audio_and_creates_folders(setup):
    app, client, music, data = setup
    (music / 'notes.txt').write_text('notes')
    (music / '.private').write_text('hidden')
    assert post(client, '/api/files/folder', {'path': 'New folder'}).status_code == 200
    assert post(client, '/api/files/folder', {'path': 'New folder'}).status_code == 409
    entries = client.get('/api/files').json['entries']
    assert any(e['name'] == 'notes.txt' for e in entries)
    assert not any(e['name'] == '.private' for e in entries)
    assert entries[0]['name'] == 'New folder'


def test_folder_trash_restore_restart_and_permanent_delete(setup):
    app, client, music, data = setup
    album = music / 'Album'; album.mkdir()
    (album / 'song.flac').write_bytes((music / 'tone.flac').read_bytes())
    (album / 'cover.jpg').write_bytes(b'artwork')
    (album / '.notes').write_bytes(b'preserve hidden sidecars too')
    (album / 'Empty disc').mkdir()
    original = checksum(album / 'song.flac')
    operation = trash(app, client, ['Album', 'Album/song.flac'])
    assert operation['status'] == 'complete', operation
    assert not album.exists()
    trash_id = operation['id']
    summary = client.get('/api/files/status').json['trash'][0]
    assert summary['roots'] == ['Album']
    assert 'items' not in summary  # Polling must not transfer whole folder manifests.
    assert (data / 'trash' / trash_id / 'files/Album/.notes').read_bytes() == b'preserve hidden sidecars too'
    # Metadata and restore survive a fresh app instance using the same journal.
    restarted = create_app(music, data); client = restarted.test_client()
    result = wait(restarted, post(client, f'/api/files/trash/{trash_id}/restore', {}))
    assert result['status'] == 'complete', result
    assert checksum(album / 'song.flac') == original
    assert (album / 'Empty disc').is_dir()
    assert (album / 'cover.jpg').read_bytes() == b'artwork'
    result = wait(restarted, post(client, f'/api/files/trash/{trash_id}/purge', {}))
    assert result['status'] == 'complete'
    assert not (data / 'trash' / trash_id).exists()
    assert checksum(album / 'song.flac') == original


def test_delete_review_rejects_changed_files(setup):
    app, client, music, data = setup
    plan = post(client, '/api/files/delete-preview', {'paths': ['tone.flac']}).json
    (music / 'tone.flac').write_bytes(b'new version')
    result = wait(app, post(client, '/api/files/delete', {'token': plan['token']}))
    assert result['status'] == 'failed'
    assert (music / 'tone.flac').read_bytes() == b'new version'


def test_failed_backup_does_not_remove_any_sources(setup, monkeypatch):
    app, client, music, data = setup
    import tagsmith.fileops as module
    original = module.shutil.copy2; calls = []
    def fail_second(source, destination):
        calls.append(source)
        if len(calls) == 2:
            raise OSError('Simulated full disk')
        return original(source, destination)
    monkeypatch.setattr(module.shutil, 'copy2', fail_second)
    result = trash(app, client, ['tone.flac', 'tone.mp3'])
    assert result['status'] == 'failed'
    assert (music / 'tone.flac').exists() and (music / 'tone.mp3').exists()
    assert app.extensions['files'].get('trash', result['id'])['status'] == 'copy-failed'


def test_new_files_during_deletion_survive_and_can_restore(setup, monkeypatch):
    app, client, music, data = setup
    album = music / 'Album'; album.mkdir(); (album / 'old.txt').write_bytes(b'old')
    original = Path.unlink
    def add_new_file(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == album / 'old.txt':
            (album / 'new.txt').write_bytes(b'new arrival')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'unlink', add_new_file)
        result = trash(app, client, ['Album'])
    assert result['status'] == 'failed'
    assert (album / 'new.txt').read_bytes() == b'new arrival'
    assert app.extensions['files'].get('trash', result['id'])['status'] == 'partial'
    restored = wait(app, post(client, f"/api/files/trash/{result['id']}/restore", {}))
    assert restored['status'] == 'complete', restored
    assert (album / 'old.txt').read_bytes() == b'old'
    assert (album / 'new.txt').read_bytes() == b'new arrival'


def test_restore_never_overwrites_a_newer_file(setup):
    app, client, music, data = setup
    result = trash(app, client, ['tone.flac'])
    assert result['status'] == 'complete'
    (music / 'tone.flac').write_bytes(b'new file under the old name')
    restored = wait(app, post(client, f"/api/files/trash/{result['id']}/restore", {}))
    assert restored['status'] == 'failed'
    assert (music / 'tone.flac').read_bytes() == b'new file under the old name'
    assert (data / 'trash' / result['id']).exists()


@pytest.mark.parametrize('path', ['', '.', '../outside', '/outside', '.hidden', 'Folder/../outside', 'Folder\\outside'])
def test_file_operations_reject_unsafe_paths(setup, path):
    app, client, music, data = setup
    assert post(client, '/api/files/delete-preview', {'paths': [path]}).status_code == 400
    assert post(client, '/api/files/folder', {'path': path}).status_code == 400


def test_upload_conflict_after_staging_retains_both_versions(setup):
    app, client, music, data = setup
    upload_id = upload(client, 'New.txt', b'uploaded')
    (music / 'New.txt').write_bytes(b'external file')
    result = wait(app, post(client, f'/api/files/uploads/{upload_id}/finish', {}))
    assert result['status'] == 'failed'
    assert (music / 'New.txt').read_bytes() == b'external file'
    assert (data / 'uploads' / upload_id / '0').read_bytes() == b'uploaded'
    assert post(client, f'/api/files/uploads/{upload_id}/discard', {}).status_code == 200
    assert (music / 'New.txt').read_bytes() == b'external file'


def test_binary_upload_protection_and_early_finish(setup):
    app, client, music, data = setup
    result = post(client, '/api/files/uploads', {'files': [{'path': 'test.txt', 'size': 4}]}).json
    summary = client.get('/api/files/status').json['uploads'][0]
    assert summary['file_count'] == 1 and 'files' not in summary
    url = f"/api/files/uploads/{result['id']}/0?offset=0"
    assert client.post(url, data=b'test').status_code == 400
    assert client.post(url, data=b'test', headers={'X-Tagsmith-Request': '1', 'Origin': 'https://evil.example'}).status_code == 400
    assert post(client, f"/api/files/uploads/{result['id']}/finish", {}).status_code == 409
    assert post(client, f"/api/files/uploads/{result['id']}/discard", {}).status_code == 200


def test_symlinks_are_excluded_from_all_file_operations(setup):
    app, client, music, data = setup
    outside = music.parent / 'outside'; outside.mkdir(); (outside / 'keep.txt').write_text('safe')
    try:
        (music / 'link').symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('Symlinks unavailable on this Windows account')
    assert client.get('/api/files?path=link').status_code == 400
    assert post(client, '/api/files/delete-preview', {'paths': ['link']}).status_code == 400
    assert post(client, '/api/files/uploads', {'files': [{'path': 'link/new.txt', 'size': 1}]}).status_code == 400
    assert (outside / 'keep.txt').read_text() == 'safe'
