import argparse
import os

from waitress import serve

from .app import create_app
from ._version import __version__


def main():
    parser = argparse.ArgumentParser(description="Tagsmith music tag editor")
    parser.add_argument("--version", action="version", version=f"Tagsmith {__version__}")
    parser.add_argument("--music", default=os.environ.get("TAGSMITH_MUSIC", "./demo-library"))
    parser.add_argument("--data", default=os.environ.get("TAGSMITH_DATA", "./data"))
    parser.add_argument("--host", default=os.environ.get("TAGSMITH_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAGSMITH_PORT", "8340")))
    args = parser.parse_args()
    os.umask(0o002)  # Keep new uploads and folders writable by the media group.
    app = create_app(args.music, args.data)
    print(f"Tagsmith: http://{args.host}:{args.port}", flush=True)
    serve(app, host=args.host, port=args.port, threads=6)


if __name__ == "__main__":
    main()
