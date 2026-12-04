"""Generate synthetic audio for local development. Requires FFmpeg on PATH."""
import json
import shutil
import subprocess
from pathlib import Path

import mutagen


def main():
    root = Path(__file__).resolve().parents[1] / "demo-library"
    marker = root / ".tagsmith-demo"
    if root.exists() and any(root.iterdir()) and not marker.exists():
        raise SystemExit("Refusing to write to a non-demo directory")
    if not shutil.which("ffmpeg"):
        raise SystemExit("Install FFmpeg first: https://ffmpeg.org/download.html")
    root.mkdir(exist_ok=True)
    marker.write_text("Synthetic Tagsmith development library\n", encoding="utf-8")
    albums = [
        ("The Quiet Hours", "Harbour Lights", "2024", "Ambient", ["First Light", "Low Tide", "Paper Boats", "A Place to Land", "After the Rain", "Harbour Lights"], "flac"),
        ("Juniper", "Soft Focus", "2025", "Indie", ["Small Talk", "Sunday Morning", "Soft Focus", "An Open Window"], "mp3"),
        ("Northbound", "Late Departures", "2023", "Electronic", ["Platform Nine", "Night Service", "Home Before Dawn"], "m4a"),
    ]
    for artist, album, year, genre, titles, extension in albums:
        folder = root / artist / album
        folder.mkdir(parents=True, exist_ok=True)
        for index, title in enumerate(titles, 1):
            path = folder / f"{index:02d} - {title}.{extension}"
            if path.exists():
                continue
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={220 + index * 55}:duration=8", "-af", "volume=0.1", str(path)], check=True)
            audio = mutagen.File(path, easy=True)
            for key, value in {"title": title, "artist": artist, "album": album, "albumartist": artist, "date": year, "genre": genre, "tracknumber": f"{index}/{len(titles)}"}.items():
                audio[key] = [value]
            audio.save()
    print(json.dumps({"library": str(root), "tracks": sum(len(a[4]) for a in albums)}))


if __name__ == "__main__":
    main()
