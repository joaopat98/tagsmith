import io
import logging
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import BadRequest, HTTPException

from .library import Library
from .store import Store
from .fileops import FileManager
from ._version import __version__


def create_app(music, data):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024
    library = Library(music)
    data_path = Path(data).resolve()
    if data_path.is_relative_to(library.root) or library.root.is_relative_to(data_path):
        raise ValueError("Music and application data directories must be separate, non-nested directories")
    store = Store(data_path, library)
    app.extensions["library"] = library
    app.extensions["store"] = store
    manager = FileManager(store)
    app.extensions["files"] = manager

    @app.before_request
    def protect_writes():
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # A custom header plus JSON prevents cross-site form submission. No CORS is enabled.
            if request.headers.get("X-Tagsmith-Request") != "1" or (not request.is_json and request.endpoint != "file_chunk"):
                raise BadRequest("Expected a Tagsmith JSON request")
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                raise BadRequest("Cross-origin writes are not allowed")

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; media-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(Exception)
    def unexpected_error(error):
        logging.exception("Tagsmith request failed")
        if isinstance(error, PermissionError):
            return jsonify(error="Permission denied. Check the music and data directory permissions."), 403
        return jsonify(error="Could not complete the request. Check the server logs for details."), 500

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        available = library.root.is_dir()
        return jsonify(status="ok" if available else "unavailable", version=__version__, library_available=available), 200 if available else 503

    @app.get("/api/browse")
    def browse():
        try:
            offset = int(request.args.get("offset", 0))
            limit = int(request.args.get("limit", 200))
        except ValueError:
            raise BadRequest("Invalid page")
        if offset < 0 or not 1 <= limit <= 200:
            raise BadRequest("Invalid page")
        with store.lock:
            return jsonify(library.browse(request.args.get("path", ""), offset, limit))

    @app.get("/api/folders")
    def folders():
        return jsonify(library.folders(request.args.get("path", "")))

    @app.get("/api/folders/search")
    def search_folders():
        return jsonify(library.search_folders(request.args.get("q"), refresh=request.args.get("refresh") == "1"))

    @app.get("/api/audio")
    def audio():
        return send_file(library.path(request.args.get("path"), audio=True), conditional=True)

    @app.get("/api/cover")
    def cover():
        with store.lock:
            content, mime = library.cover(library.path(request.args.get("path"), audio=True))
        if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
            raise BadRequest("Unsupported cover image")
        return send_file(io.BytesIO(content), mimetype=mime)

    def body():
        value = request.get_json()
        if not isinstance(value, dict):
            raise BadRequest("Expected a JSON object")
        return value

    @app.get('/api/files')
    def file_listing():
        return jsonify(manager.browse(request.args.get('path', '')))

    @app.post('/api/files/folder')
    def new_folder():
        manager.mkdir(body().get('path'))
        return jsonify(ok=True)

    @app.post('/api/files/uploads')
    def begin_file_upload():
        payload = body()
        value = manager.begin_upload(payload.get('path', ''), payload.get('files'))
        return jsonify(id=value['id'])

    @app.post('/api/files/uploads/<upload_id>/<int:index>')
    def file_chunk(upload_id, index):
        manager.chunk(upload_id, index, request.args.get('offset', type=int), request.content_length, request.stream)
        return jsonify(ok=True)

    @app.post('/api/files/uploads/<upload_id>/finish')
    def finish_file_upload(upload_id):
        return jsonify(manager.start('upload', upload_id)), 202

    @app.post('/api/files/uploads/<upload_id>/discard')
    def discard_file_upload(upload_id):
        manager.discard_upload(upload_id)
        return jsonify(ok=True)

    @app.post('/api/files/delete-preview')
    def preview_file_delete():
        return jsonify(manager.preview_delete(body().get('paths')))

    @app.post('/api/files/delete')
    def delete_files():
        return jsonify(manager.start('trash', body().get('token'))), 202

    @app.get('/api/files/status')
    def file_status():
        import shutil
        return jsonify(operations=manager.records('operation', 20),
                       uploads=[dict(id=u['id'], created=u['created'], status=u['status'],
                                     total=u['total'], file_count=len(u['files']))
                                for u in manager.records('upload') if u['status'] not in {'complete', 'discarded'}],
                       trash=[{k:t[k] for k in ['id', 'created', 'status', 'roots', 'total']}
                              for t in manager.records('trash') if t['status'] != 'purged'],
                       trash_free=shutil.disk_usage(manager.data).free)

    @app.post('/api/files/trash/<trash_id>/restore')
    def restore_files(trash_id):
        return jsonify(manager.start('restore', trash_id)), 202

    @app.post('/api/files/trash/<trash_id>/purge')
    def purge_files(trash_id):
        return jsonify(manager.start('purge', trash_id)), 202

    @app.post("/api/artwork")
    def upload_artwork():
        return jsonify(store.upload_artwork(body().get("data")))

    @app.get("/api/artwork/<asset_id>")
    def artwork_asset(asset_id):
        content, metadata = store.artwork(asset_id)
        return send_file(io.BytesIO(content), mimetype=metadata["mime"])

    @app.post("/api/preview")
    def preview():
        return jsonify(store.preview(body().get("edits")))

    @app.post("/api/apply")
    def apply():
        return jsonify(store.apply(body().get("token")))

    @app.get("/api/history")
    def history():
        return jsonify(jobs=store.history())

    @app.post("/api/undo")
    def undo():
        job_id = body().get("id")
        if not isinstance(job_id, str):
            raise BadRequest("Choose an edit to undo")
        return jsonify(store.undo(job_id))

    return app
