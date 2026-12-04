"""Durable change journal, optimistic concurrency checks, and full-file backups.

Run one application process: the lock serializes writes and undo across threads.
"""
import json
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from werkzeug.exceptions import BadRequest, Conflict, NotFound


class Store:
    def __init__(self, data, library):
        self.data = Path(data).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.library = library
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, created REAL, payload TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, status TEXT, payload TEXT, error TEXT)")
            db.execute("UPDATE jobs SET status='interrupted', error='Process stopped during operation. Backups retained for recovery.' WHERE status IN ('saving', 'undoing')")

    def db(self):
        return sqlite3.connect(self.data / "journal.sqlite3")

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
                changes = self.library.validate_changes(edit.get("changes"))
                changes = {key: values for key, values in changes.items() if current["tags"][key] != values}
                if changes:
                    plan.append({"path": relative, "revision": current["revision"], "before":
                                 {key: current["tags"][key] for key in changes}, "after": changes})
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
                    self.library.write(path, file["after"])
                    verified = self.library.read(path)
                    if any(verified["tags"][k] != v for k, v in file["after"].items()):
                        raise BadRequest(f"{path.name} did not retain the requested tags")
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
                 [{"path": f["path"], "before": f["before"], "after": f["after"]} for f in json.loads(row[3])],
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

