"""Chunked uploads and recoverable file management for a single library process."""
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import secrets
import shutil
import stat
import threading
import time

from werkzeug.exceptions import BadRequest, Conflict, NotFound


RESERVE = 64 * 1024**2


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class FileManager:
    def __init__(self, store):
        self.store, self.library, self.data = store, store.library, store.data
        self.lock = threading.RLock()
        self.active = False
        with store.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS file_records (id TEXT, kind TEXT, created REAL, document TEXT, PRIMARY KEY(kind,id))')
            for record_id, document in db.execute("SELECT id,document FROM file_records WHERE kind='operation'").fetchall():
                record = json.loads(document)
                if record['status'] == 'running':
                    record.update(status='interrupted', error='Service restarted. Staged uploads and trash copies were retained; review the library before retrying.')
                    db.execute("UPDATE file_records SET document=? WHERE id=? AND kind='operation'", (json.dumps(record), record_id))

    def put(self, kind, value):
        with self.store.db() as db:
            db.execute('INSERT OR REPLACE INTO file_records VALUES (?,?,?,?)',
                       (value['id'], kind, value['created'], json.dumps(value)))

    def get(self, kind, record_id):
        if not isinstance(record_id, str) or len(record_id) != 32 or any(c not in '0123456789abcdef' for c in record_id):
            raise BadRequest('Invalid operation reference')
        with self.store.db() as db:
            row = db.execute('SELECT document FROM file_records WHERE id=? AND kind=?', (record_id, kind)).fetchone()
        if not row:
            raise NotFound('This operation is no longer available')
        return json.loads(row[0])

    def records(self, kind, limit=100):
        with self.store.db() as db:
            return [json.loads(row[0]) for row in db.execute(
                'SELECT document FROM file_records WHERE kind=? ORDER BY created DESC LIMIT ?', (kind, limit))]

    def target(self, relative, root=False, internal=False):
        if not isinstance(relative, str) or '\\' in relative or '\x00' in relative:
            raise BadRequest('Invalid file path')
        parts = relative.split('/') if relative else []
        if not parts and not root:
            raise BadRequest('The library root cannot be changed')
        if any(not p or p in {'.', '..'} or (p.startswith('.') and not internal) or len(p.encode('utf-8')) > 255 for p in parts):
            raise BadRequest('Choose a relative path without hidden folders or parent references')
        path = self.library.root
        for part in parts:
            path = path / part
            if path.is_symlink():
                raise BadRequest('Symbolic links are not supported')
        if not path.resolve().is_relative_to(self.library.root):
            raise BadRequest('Path is outside the music library')
        return path

    def browse(self, relative):
        folder = self.target(relative, root=True)
        if not folder.is_dir():
            raise NotFound('Folder no longer exists')
        entries = []
        for path in folder.iterdir():
            if path.name.startswith('.') or path.is_symlink():
                continue
            if path.is_dir() or path.is_file():
                entries.append(dict(path=self.library.relative(path), name=path.name,
                                    folder=path.is_dir(), size=None if path.is_dir() else path.stat().st_size))
            if len(entries) > 5000:
                raise BadRequest('Folder has too many entries; use smaller subfolders')
        return dict(path=relative, entries=sorted(entries, key=lambda e: (not e['folder'], e['name'].casefold())))

    def mkdir(self, relative):
        with self.store.lock:
            path = self.target(relative)
            if not path.parent.is_dir():
                raise BadRequest('Choose an existing parent folder')
            try:
                path.mkdir(mode=0o775)
            except FileExistsError:
                raise Conflict('A file or folder already has that name')
            self.library._folder_index_time = 0

    def begin_upload(self, relative, files):
        folder = self.target(relative, root=True)
        if not folder.is_dir() or not isinstance(files, list) or not 1 <= len(files) <= 500:
            raise BadRequest('Choose an existing destination and between 1 and 500 files')
        manifest, seen, total = [], set(), 0
        for file in files:
            if not isinstance(file, dict) or type(file.get('size')) is not int or not 0 <= file['size'] <= 10 * 1024**3:
                raise BadRequest('Invalid upload size')
            name = file.get('path')
            if not isinstance(name, str) or not name:
                raise BadRequest('Invalid upload name')
            destination = (relative + '/' if relative else '') + name
            path = self.target(destination)
            if destination in seen or path.exists():
                raise Conflict('Uploads never overwrite existing files: ' + destination)
            for parent in path.parents:
                if parent == self.library.root:
                    break
                if parent.exists() and not parent.is_dir():
                    raise Conflict('An upload parent is a file')
            seen.add(destination); total += file['size']
            manifest.append(dict(path=destination, size=file['size']))
        for path in seen:
            if any(parent.as_posix() in seen for parent in PurePosixPath(path).parents if str(parent) != '.'):
                raise Conflict('A file cannot also be an upload folder')
        if total > 10 * 1024**3:
            raise BadRequest('Upload at most 10 GB per batch')
        if min(shutil.disk_usage(self.data).free, shutil.disk_usage(folder).free) < total + RESERVE:
            raise Conflict('Not enough free space for this upload')
        value = dict(id=secrets.token_hex(16), created=time.time(), status='uploading', files=manifest, total=total)
        stage = self.data / 'uploads' / value['id']; stage.mkdir(parents=True)
        for index in range(len(manifest)):
            (stage / str(index)).touch()
        self.put('upload', value)
        return value

    def chunk(self, upload_id, index, offset, length, stream):
        if length is None or not 0 < length <= 8 * 1024**2:
            raise BadRequest('Upload chunks must be between 1 byte and 8 MB')
        with self.lock:
            upload = self.get('upload', upload_id)
            if upload['status'] != 'uploading' or index >= len(upload['files']):
                raise Conflict('This upload is not accepting data')
            path = self.data / 'uploads' / upload_id / str(index)
            size = path.stat().st_size
            if offset != size or size + length > upload['files'][index]['size']:
                raise Conflict('Upload offset or size does not match')
            if shutil.disk_usage(self.data).free < length + RESERVE:
                raise Conflict('Not enough upload disk space')
            try:
                with path.open('ab') as out:
                    copied = 0
                    while block := stream.read(min(1024**2, length - copied)):
                        out.write(block); copied += len(block)
                        if copied == length:
                            break
                    if copied != length:
                        raise BadRequest('Upload chunk was incomplete')
            except Exception:
                with path.open('ab') as out:
                    out.truncate(size)
                raise

    def snapshot(self, paths):
        if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
            raise BadRequest('Choose between 1 and 100 files or folders')
        roots = sorted(set(paths)) if all(isinstance(p, str) for p in paths) else []
        if not roots:
            raise BadRequest('Invalid selection')
        roots = [p for p in roots if not any(p.startswith(parent + '/') for parent in roots if parent != p)]
        items = []
        for relative in roots:
            selected = self.target(relative)
            if not selected.exists():
                raise NotFound('A selected file or folder no longer exists')
            pending = [selected]
            while pending:
                path = pending.pop()
                mode = path.lstat().st_mode
                if path.is_symlink() or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise BadRequest('Folders containing links or special files cannot be deleted')
                items.append(dict(path=self.library.relative(path), folder=path.is_dir(),
                                  size=0 if path.is_dir() else path.stat().st_size,
                                  revision=self.library.revision(path)))
                if len(items) > 10000:
                    raise BadRequest('Choose smaller folders: maximum 10,000 entries per operation')
                if path.is_dir():
                    pending.extend(path.iterdir())
        return roots, items

    def preview_delete(self, paths):
        with self.store.lock:
            roots, items = self.snapshot(paths)
        total = sum(i['size'] for i in items)
        if shutil.disk_usage(self.data).free < total + RESERVE:
            raise Conflict('Not enough data-disk space for a recoverable trash copy')
        plan = dict(id=secrets.token_hex(16), created=time.time(), roots=roots, items=items, total=total)
        self.put('delete-plan', plan)
        return dict(token=plan['id'], paths=roots, files=sum(not i['folder'] for i in items), bytes=total)

    def start(self, action, reference):
        with self.lock:
            if self.active:
                raise Conflict('Wait for the current file operation to finish')
            if action == 'upload':
                upload = self.get('upload', reference)
                if upload['status'] != 'uploading':
                    raise Conflict('This upload was already submitted; check operations')
                for index, item in enumerate(upload['files']):
                    if (self.data / 'uploads' / reference / str(index)).stat().st_size != item['size']:
                        raise Conflict('Wait for every file to finish uploading')
                upload['status'] = 'committing'; self.put('upload', upload)
            elif action == 'trash':
                plan = self.get('delete-plan', reference)
                if plan.get('used') or plan['created'] < time.time() - 1800:
                    raise Conflict('Delete review expired; review the selection again')
                plan['used'] = True; self.put('delete-plan', plan)
            elif action not in {'restore', 'purge'}:
                raise BadRequest('Unknown operation')
            else:
                self.get('trash', reference)
            operation = dict(id=secrets.token_hex(16), created=time.time(), action=action,
                             reference=reference, status='running', processed=0)
            self.put('operation', operation); self.active = True
            threading.Thread(target=self.work, args=(operation,), daemon=True).start()
            return operation

    def check(self, items):
        for item in items:
            path = self.target(item['path'], internal=True)
            if not path.exists() or self.library.revision(path) != item['revision']:
                raise Conflict('Library changed since review; no further files will be removed')

    def progress(self, operation):
        operation['processed'] += 1
        self.put('operation', operation)

    def trash(self, operation):
        plan = self.get('delete-plan', operation['reference'])
        with self.store.lock:
            self.check(plan['items'])
        if shutil.disk_usage(self.data).free < plan['total'] + RESERVE:
            raise Conflict('Not enough space for trash copies')
        trash = dict(id=operation['id'], created=time.time(), status='copying',
                     roots=plan['roots'], items=plan['items'], total=plan['total'])
        self.put('trash', trash)
        directory = self.data / 'trash' / trash['id'] / 'files'
        try:
            for item in trash['items']:
                source = self.target(item['path'], internal=True)
                destination = directory / item['path']
                if item['folder']:
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    self.check([item]); destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
                    item['digest'] = checksum(destination)
                    if checksum(source) != item['digest']:
                        raise Conflict('Trash copy did not match the source')
                    self.check([item]); self.progress(operation)
            trash['status'] = 'backed-up'; self.put('trash', trash)
            # Never recursively remove a live folder: new files must survive races.
            with self.store.lock:
                self.check(trash['items'])
                for item in trash['items']:
                    if not item['folder']:
                        self.check([item]); self.target(item['path'], internal=True).unlink()
                for item in sorted((i for i in trash['items'] if i['folder']), key=lambda i: len(i['path']), reverse=True):
                    self.target(item['path'], internal=True).rmdir()
            trash['status'] = 'trashed'; self.put('trash', trash)
        except Exception:
            trash['status'] = 'partial' if trash['status'] == 'backed-up' else 'copy-failed'
            self.put('trash', trash)
            raise

    def publish(self, source, destination, expected):
        self.target(self.library.relative(destination), internal=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.parent / ('.tagsmith-upload-' + secrets.token_hex(16))
        try:
            shutil.copyfile(source, temp)
            if checksum(temp) != expected:
                raise Conflict('Copied file did not pass checksum verification')
            with self.store.lock:
                self.target(self.library.relative(destination), internal=True)
                try:
                    os.link(temp, destination)
                except FileExistsError:
                    raise Conflict('Destination already exists; it was not overwritten')
        finally:
            temp.unlink(missing_ok=True)

    def commit_upload(self, operation):
        upload = self.get('upload', operation['reference'])
        for item in upload['files']:
            if self.target(item['path']).exists():
                raise Conflict('Destination already exists: ' + item['path'])
        if shutil.disk_usage(self.library.root).free < upload['total'] + RESERVE:
            raise Conflict('Not enough music-disk space to publish this upload')
        for index, item in enumerate(upload['files']):
            source = self.data / 'uploads' / upload['id'] / str(index)
            destination = self.target(item['path'])
            if destination.exists():
                raise Conflict('Destination already exists: ' + item['path'])
            self.publish(source, destination, checksum(source))
            self.progress(operation)
        upload['status'] = 'complete'; self.put('upload', upload)
        shutil.rmtree(self.data / 'uploads' / upload['id'])

    def restore(self, operation):
        trash = self.get('trash', operation['reference'])
        if trash['status'] not in {'trashed', 'partial', 'backed-up'}:
            raise Conflict('This trash copy is not ready to restore')
        directory = self.data / 'trash' / trash['id'] / 'files'
        required = 0
        for item in trash['items']:
            destination = self.target(item['path'], internal=True)
            if item['folder']:
                if destination.exists() and not destination.is_dir():
                    raise Conflict('Restore destination is a file')
            else:
                if checksum(directory / item['path']) != item.get('digest'):
                    raise Conflict('Trash copy changed; restore stopped')
                if destination.exists() and (not destination.is_file() or checksum(destination) != item['digest']):
                    raise Conflict('Restore would overwrite a different file: ' + item['path'])
                if not destination.exists():
                    required += item['size']
        if shutil.disk_usage(self.library.root).free < required + RESERVE:
            raise Conflict('Not enough music-disk space to restore')
        for item in trash['items']:
            destination = self.target(item['path'], internal=True)
            if item['folder']:
                destination.mkdir(parents=True, exist_ok=True)
            elif not destination.exists():
                self.publish(directory / item['path'], destination, item['digest'])
            elif not destination.is_file() or checksum(destination) != item['digest']:
                raise Conflict('Restore destination changed; nothing was overwritten')
            self.progress(operation)
        for item in trash['items']:
            if not item['folder'] and checksum(self.target(item['path'], internal=True)) != item['digest']:
                raise Conflict('Restored file changed; trash copies were retained')
        trash['status'] = 'restored'; self.put('trash', trash)

    def purge(self, operation):
        trash = self.get('trash', operation['reference'])
        directory = self.data / 'trash' / trash['id']
        if directory.exists():
            shutil.rmtree(directory)
        trash['status'] = 'purged'; self.put('trash', trash)

    def work(self, operation):
        try:
            {'upload': self.commit_upload, 'trash': self.trash, 'restore': self.restore, 'purge': self.purge}[operation['action']](operation)
            operation['status'] = 'complete'
        except Exception as exc:
            logging.exception('File operation %s failed', operation['id'])
            operation.update(status='failed', error=str(exc))
        finally:
            self.library._folder_index_time = 0
            with self.lock:
                try:
                    self.put('operation', operation)
                finally:
                    self.active = False

    def discard_upload(self, upload_id):
        with self.lock:
            upload = self.get('upload', upload_id)
            if self.active or upload['status'] == 'complete':
                raise Conflict('Wait for the current operation to finish')
            directory = self.data / 'uploads' / upload_id
            if directory.exists():
                shutil.rmtree(directory)
            upload['status'] = 'discarded'; self.put('upload', upload)
