"""Durable change journal, optimistic concurrency checks, and full-file backups.

Run one application process: the lock serializes writes and undo across threads.
"""
import json
import base64
import binascii
import hashlib
import io
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from werkzeug.exceptions import BadRequest, Conflict, NotFound
from PIL import Image, UnidentifiedImageError


class Store:
    def __init__(self, data, library):
        self.data = Path(data).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.library = library
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, created REAL, payload TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, status TEXT, payload TEXT, error TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS artwork (id TEXT PRIMARY KEY, metadata TEXT)")
            db.execute("UPDATE jobs SET status='interrupted', error='Process stopped during operation. Backups retained for recovery.' WHERE status IN ('saving', 'undoing')")

    def db(self):
        return sqlite3.connect(self.data / "journal.sqlite3")

    def upload_artwork(self, encoded):
        if not isinstance(encoded, str) or len(encoded) > 11_200_000:
            raise BadRequest("Choose a JPEG or PNG image up to 8 MB")
        try:
            content = base64.b64decode(encoded, validate=True)
            if not content or len(content) > 8 * 1024 * 1024:
                raise BadRequest("Choose an image up to 8 MB")
            with Image.open(io.BytesIO(content)) as image:
                if image.format not in ("PNG", "JPEG") or image.width * image.height > 30_000_000:
                    raise BadRequest("Choose a JPEG or PNG up to 30 megapixels")
                image.load()
                metadata = {"mime": Image.MIME[image.format], "width": image.width, "height": image.height, "size": len(content), "digest": hashlib.sha256(content).hexdigest()}
        except (binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise BadRequest("This file is not a valid JPEG or PNG image") from exc
        asset_id = secrets.token_hex(16)
        directory = self.data / "artwork"
        directory.mkdir(exist_ok=True)
        (directory / asset_id).write_bytes(content)
        metadata.update(id=asset_id, url=f"/api/artwork/{asset_id}")
        with self.db() as db:
            db.execute("INSERT INTO artwork VALUES (?, ?)", (asset_id, json.dumps(metadata)))
        return metadata

    def artwork(self, asset_id):
        if not isinstance(asset_id, str) or len(asset_id) != 32 or any(c not in "0123456789abcdef" for c in asset_id):
            raise BadRequest("Invalid artwork reference")
        with self.db() as db:
            row = db.execute("SELECT metadata FROM artwork WHERE id=?", (asset_id,)).fetchone()
        if row is None:
            raise NotFound("Artwork is no longer available. Choose the image again.")
        metadata = json.loads(row[0])
        return (self.data / "artwork" / asset_id).read_bytes(), metadata

    def preview(self, edits):
        if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
            raise BadRequest("Select between 1 and 100 tracks")
        with self.lock:
            plan, seen = [], set()
            for edit in edits:
                if not isinstance(edit, dict):
                    raise BadRequest("Invalid track edit")
                path = self.library.path(edit.get("path"), audio=True)
                relative = self.library.relative(path)
                if relative in seen:
                    raise BadRequest("A track can only appear once in a batch")
                seen.add(relative)
                current = self.library.read(path)
                if current["revision"] != edit.get("revision"):
                    raise Conflict(f"{path.name} changed. Refresh the folder before editing.")
                changes = edit.get("changes")
                if changes or "artwork" not in edit:
                    changes = self.library.validate_changes(changes)
                elif not isinstance(changes, dict):
                    raise BadRequest("Invalid tag changes")
                changes = {key: values for key, values in changes.items() if current["tags"][key] != values}
                file = {"path": relative, "revision": current["revision"], "before":
                        {key: current["tags"][key] for key in changes}, "after": changes}
                if "artwork" in edit:
                    before = self.library.embedded_cover(path)
                    after = self.artwork(edit["artwork"])[1] if edit["artwork"] is not None else None
                    before_digest = hashlib.sha256(before[0]).hexdigest() if before else None
                    if before_digest != (after["digest"] if after else None):
                        file.update(artwork=edit["artwork"], artwork_before=bool(before), artwork_after=after)
                if changes or "artwork" in file:
                    plan.append(file)
            if not plan:
                raise BadRequest("There are no tag changes to save")
            token = secrets.token_urlsafe(24)
            with self.db() as db:
                db.execute("DELETE FROM plans WHERE created < ?", (time.time() - 1800,))
                db.execute("INSERT INTO plans VALUES (?, ?, ?)", (token, time.time(), json.dumps(plan)))
            return {"token": token, "files": plan}

    def record(self, job_id, status, files, error=None):
        with self.db() as db:
            db.execute("UPDATE jobs SET status=?, payload=?, error=? WHERE id=?",
                       (status, json.dumps(files), error, job_id))

    def apply(self, token):
        if not isinstance(token, str):
            raise BadRequest("Review changes before saving")
        with self.lock:
            with self.db() as db:
                row = db.execute("SELECT created, payload FROM plans WHERE id=?", (token,)).fetchone()
            if row is None or row[0] < time.time() - 1800:
                raise Conflict("Review expired or was already saved. Review the changes again.")
            files = json.loads(row[1])
            paths = [self.library.path(f["path"], audio=True) for f in files]
            for path, file in zip(paths, files):
                if self.library.revision(path) != file["revision"]:
                    raise Conflict(f"{path.name} changed since review. Refresh before editing.")
            required = sum(p.stat().st_size for p in paths)
            if shutil.disk_usage(self.data).free < required + 64 * 1024 * 1024:
                raise BadRequest("Not enough space for full-file backups")
            job_id = secrets.token_hex(12)
            backup_dir = self.data / "backups" / job_id
            backup_dir.mkdir(parents=True)
            try:
                for index, (path, file) in enumerate(zip(paths, files)):
                    file["backup"] = f"backups/{job_id}/{index:04d}{path.suffix.lower()}"
                    shutil.copy2(path, self.data / file["backup"])
                    if self.library.revision(path) != file["revision"]:
                        raise Conflict(f"{path.name} changed while preparing backups")
            except Exception:
                shutil.rmtree(backup_dir)
                raise
            with self.db() as db:
                db.execute("INSERT INTO jobs VALUES (?, ?, 'saving', ?, NULL)",
                           (job_id, time.time(), json.dumps(files)))
                db.execute("DELETE FROM plans WHERE id=?", (token,))
            attempted = []
            try:
                for path, file in zip(paths, files):
                    # Check again immediately before each write; external editors remain external.
                    if self.library.revision(path) != file["revision"]:
                        raise Conflict(f"{path.name} changed during this batch")
                    attempted.append((path, file))
                    if file["after"]:
                        self.library.write(path, file["after"])
                    if "artwork" in file:
                        asset = self.artwork(file["artwork"]) if file["artwork"] is not None else None
                        self.library.write_artwork(path, (asset[0], asset[1]["mime"]) if asset else None)
                    verified = self.library.read(path)
                    if any(verified["tags"][k] != v for k, v in file["after"].items()):
                        raise BadRequest(f"{path.name} did not retain the requested tags")
                    if "artwork" in file:
                        cover = self.library.embedded_cover(path)
                        digest = hashlib.sha256(cover[0]).hexdigest() if cover else None
                        if digest != (file["artwork_after"]["digest"] if file["artwork_after"] else None):
                            raise BadRequest(f"{path.name} did not retain the requested artwork")
                    file["saved_revision"] = verified["revision"]
                    self.record(job_id, "saving", files)
                self.record(job_id, "saved", files)
            except Exception as exc:
                failures = []
                for path, file in reversed(attempted):
                    try:
                        shutil.copyfile(self.data / file["backup"], path)
                    except Exception as rollback_error:
                        failures.append(f"{path.name}: {rollback_error}")
                error = str(exc) + ("; recovery required: " + "; ".join(failures) if failures else "; attempted writes restored from backup")
                self.record(job_id, "recovery_needed" if failures else "failed", files, error)
                raise Conflict(error) from exc
            return {"id": job_id, "count": len(files)}

    def history(self):
        with self.db() as db:
            rows = db.execute("SELECT id, created, status, payload, error FROM jobs ORDER BY created DESC LIMIT 50").fetchall()
        return [{"id": row[0], "created": row[1], "status": row[2], "files":
                 [{"path": f["path"], "before": f["before"], "after": f["after"], "artwork_changed": "artwork" in f} for f in json.loads(row[3])],
                 "error": row[4]} for row in rows]

    def undo(self, job_id):
        with self.lock:
            with self.db() as db:
                row = db.execute("SELECT status, payload FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise NotFound("Edit not found")
            if row[0] != "saved":
                raise Conflict("Only saved edits can be undone")
            files = json.loads(row[1])
            paths = [self.library.path(f["path"], audio=True) for f in files]
            for path, file in zip(paths, files):
                if self.library.revision(path) != file.get("saved_revision"):
                    raise Conflict(f"{path.name} changed after this edit. Undo would overwrite newer changes.")
                if not (self.data / file["backup"]).is_file():
                    raise Conflict("A backup is missing. Nothing was restored.")
            self.record(job_id, "undoing", files)
            try:
                for path, file in zip(paths, files):
                    shutil.copyfile(self.data / file["backup"], path)
                self.record(job_id, "undone", files)
            except Exception as exc:
                self.record(job_id, "recovery_needed", files, str(exc))
                raise Conflict("Undo was interrupted. Full-file backups are retained for recovery.") from exc
            return {"count": len(files)}
