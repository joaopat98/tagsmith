"""Filesystem boundary and format-independent metadata handling."""
import base64
import hashlib
import io
import os
import re
import threading
import time
from pathlib import Path

import mutagen
from mutagen.easymp4 import EasyMP4Tags
from mutagen.flac import Picture
from werkzeug.exceptions import BadRequest, NotFound

EasyMP4Tags.RegisterTextKey("albumartist", "aART")
EasyMP4Tags.RegisterTextKey("composer", "\u00a9wrt")

EXTENSIONS = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".m4b", ".wv"}
FIELDS = ("title", "artist", "album", "albumartist", "date", "genre", "tracknumber", "discnumber", "composer")
APE_KEYS = {"albumartist": "Album Artist", "date": "Year", "tracknumber": "Track", "discnumber": "Disc"}


class Library:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Music directory must be a directory")
        self._folder_index = None
        self._folder_index_time = 0
        self._folder_index_lock = threading.Lock()

    def path(self, relative="", audio=False):
        if not isinstance(relative, str) or "\x00" in relative or "\\" in relative:
            raise BadRequest("Invalid library path")
        candidate = self.root / relative
        # Reject symlinks, including links inside the library, for both reads and writes.
        if candidate.is_absolute() and not candidate.is_relative_to(self.root):
            raise BadRequest("Path is outside the music library")
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, ValueError):
            raise NotFound("File or folder no longer exists")
        if not resolved.is_relative_to(self.root):
            raise BadRequest("Path is outside the music library")
        current = candidate
        while current != self.root:
            if current.is_symlink():
                raise BadRequest("Symbolic links are not supported")
            if current.parent == current:
                raise BadRequest("Invalid library path")
            current = current.parent
        if audio and (not resolved.is_file() or resolved.suffix.lower() not in EXTENSIONS):
            raise BadRequest("Unsupported audio file")
        return resolved

    def relative(self, path):
        value = path.relative_to(self.root).as_posix()
        return "" if value == "." else value

    @staticmethod
    def revision(path):
        s = path.stat()
        return hashlib.sha256(f"{s.st_mtime_ns}:{s.st_ctime_ns}:{s.st_size}:{s.st_ino}".encode()).hexdigest()

    def read(self, path):
        audio = mutagen.File(path, easy=True)
        if audio is None:
            raise BadRequest(f"Cannot read audio: {path.name}")
        tags = {key: list(audio.get(APE_KEYS.get(key, key) if path.suffix.lower() == ".wv" else key, [])) for key in FIELDS}
        return {"path": self.relative(path), "name": path.name, "tags": tags,
                "revision": self.revision(path), "duration": round(audio.info.length, 2),
                "format": path.suffix[1:].upper(), "size": path.stat().st_size,
                "writable": os.access(path, os.W_OK)}

    def browse(self, relative="", offset=0, limit=200):
        folder = self.path(relative)
        if not folder.is_dir():
            raise BadRequest("Choose a folder")
        folders, files = [], []
        for entry in folder.iterdir():
            if entry.is_symlink() or entry.name.startswith("."):
                continue
            if entry.is_dir():
                folders.append({"name": entry.name, "path": self.relative(entry)})
            elif entry.suffix.lower() in EXTENSIONS and entry.is_file():
                files.append(entry)
        folders.sort(key=lambda f: f["name"].casefold())
        files.sort(key=lambda p: p.name.casefold())
        tracks = []
        for file in files[offset:offset + limit]:
            try:
                tracks.append(self.read(file))
            except Exception as exc:
                tracks.append({"name": file.name, "path": self.relative(file), "error": str(exc)})
        return {"path": self.relative(folder), "folders": folders, "tracks": tracks,
                "total": len(files), "offset": offset, "limit": limit}

    def folders(self, relative=""):
        """List just one directory level without opening audio or descending into it."""
        folder = self.path(relative)
        if not folder.is_dir():
            raise BadRequest("Choose a folder")
        folders = [
            {"name": entry.name, "path": self.relative(entry)}
            for entry in folder.iterdir()
            if not entry.name.startswith(".") and not entry.is_symlink() and entry.is_dir()
        ]
        folders.sort(key=lambda entry: entry["name"].casefold())
        return {"path": self.relative(folder), "folders": folders}

    def search_folders(self, query, refresh=False, limit=200):
        if not isinstance(query, str) or not query.strip() or len(query) > 200 or "\x00" in query:
            raise BadRequest("Enter a folder name or path up to 200 characters")
        query = query.strip()
        with self._folder_index_lock:
            if refresh or self._folder_index is None or time.monotonic() - self._folder_index_time > 60:
                directories, skipped = [], []
                for parent, names, _ in os.walk(self.root, followlinks=False, onerror=skipped.append):
                    names[:] = [name for name in names if not name.startswith(".") and not (Path(parent) / name).is_symlink()]
                    directories.extend(self.relative(Path(parent) / name) for name in names)
                directories.sort(key=str.casefold)
                self._folder_index = (directories, len(skipped))
                self._folder_index_time = time.monotonic()
            directories, skipped = self._folder_index
            matches = [path for path in directories if query.casefold() in path.casefold()]
        return {"query": query, "folders": [{"path": path, "name": path.rsplit("/", 1)[-1]} for path in matches[:limit]],
                "total": len(matches), "limit": limit, "skipped": skipped}

    def validate_changes(self, changes):
        if not isinstance(changes, dict) or not changes or set(changes) - set(FIELDS):
            raise BadRequest("Choose supported fields to change")
        for key, values in changes.items():
            if not isinstance(values, list) or len(values) > 30:
                raise BadRequest("Tag values must be a list of up to 30 strings")
            if any(not isinstance(v, str) or len(v) > 4000 or "\x00" in v for v in values):
                raise BadRequest("Invalid tag value")
            if key in ("tracknumber", "discnumber") and values:
                if len(values) != 1 or not re.fullmatch(r"[1-9]\d*(/[1-9]\d*)?", values[0]):
                    raise BadRequest("Track and disc numbers must look like 3 or 3/12")
                parts = [int(p) for p in values[0].split("/")]
                if len(parts) == 2 and parts[0] > parts[1]:
                    raise BadRequest("Track or disc number cannot exceed its total")
        return changes

    def write(self, path, changes):
        audio = mutagen.File(path, easy=True)
        if audio is None:
            raise BadRequest(f"Cannot read audio: {path.name}")
        if audio.tags is None:
            audio.add_tags()
        for key, values in changes.items():
            if path.suffix.lower() == ".wv":
                key = APE_KEYS.get(key, key)
            if values:
                audio[key] = values
            elif key in audio:
                del audio[key]
        audio.save()

    def embedded_cover(self, path):
        raw = mutagen.File(path)
        if raw is not None:
            if getattr(raw, "pictures", None):
                pic = raw.pictures[0]
                return pic.data, pic.mime
            if raw.tags:
                for tag in raw.tags.values():
                    if getattr(tag, "FrameID", None) == "APIC":
                        return tag.data, tag.mime
                if "covr" in raw.tags:
                    pic = raw.tags["covr"][0]
                    return bytes(pic), "image/png" if pic.imageformat == 14 else "image/jpeg"
                if "metadata_block_picture" in raw.tags:
                    pic = Picture(base64.b64decode(raw.tags["metadata_block_picture"][0]))
                    return pic.data, pic.mime
                if "coverart" in raw.tags:
                    return base64.b64decode(raw.tags["coverart"][0]), raw.tags.get("coverartmime", ["image/jpeg"])[0]
                if "Cover Art (Front)" in raw.tags:
                    value = raw.tags["Cover Art (Front)"].value
                    name, content = value.split(b"\x00", 1)
                    return content, "image/png" if name.lower().endswith(b".png") else "image/jpeg"
        return None

    def cover(self, path):
        embedded = self.embedded_cover(path)
        if embedded:
            return embedded
        for name in ("cover.jpg", "folder.jpg", "front.jpg", "cover.png", "folder.png"):
            candidate = path.parent / name
            if candidate.exists() and not candidate.is_symlink() and candidate.stat().st_size < 15_000_000:
                return candidate.read_bytes(), "image/png" if name.endswith("png") else "image/jpeg"
        raise NotFound("No cover artwork")

    def write_artwork(self, path, artwork):
        """Set embedded cover artwork, or remove it. Folder images are never changed."""
        from mutagen.apev2 import APEBinaryValue
        from mutagen.id3 import APIC
        from mutagen.mp4 import MP4Cover
        from PIL import Image

        picture = None
        if artwork:
            content, mime = artwork
            picture = Picture()
            picture.type, picture.mime, picture.data = 3, mime, content
            with Image.open(io.BytesIO(content)) as image:
                picture.width, picture.height = image.size
                picture.depth = len(image.getbands()) * (16 if image.mode.startswith("I;16") else 8)

        audio = mutagen.File(path)
        if audio is None:
            raise BadRequest("Cannot read this audio file")
        if audio.tags is None:
            audio.add_tags()
        extension = path.suffix.lower()
        if extension == ".mp3":
            audio.tags.delall("APIC")
            if artwork:
                content, mime = artwork
                audio.tags.add(APIC(mime=mime, type=3, desc="Front cover", data=content))
        elif extension == ".flac":
            audio.clear_pictures()
            if artwork:
                audio.add_picture(picture)
        elif extension in (".m4a", ".m4b"):
            audio.tags.pop("covr", None)
            if artwork:
                content, mime = artwork
                audio.tags["covr"] = [MP4Cover(content, imageformat=MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG)]
        elif extension in (".ogg", ".opus"):
            for key in ("metadata_block_picture", "coverart", "coverartmime"):
                if key in audio.tags:
                    del audio.tags[key]
            if artwork:
                audio.tags["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]
        elif extension == ".wv":
            audio.tags.pop("Cover Art (Front)", None)
            if artwork:
                content, mime = artwork
                audio.tags["Cover Art (Front)"] = APEBinaryValue((b"cover.png" if mime == "image/png" else b"cover.jpg") + b"\x00" + content)
        else:
            raise BadRequest("Artwork editing is not supported for this format")
        audio.save()
