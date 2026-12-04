# Contributing to Tagsmith

Use the `dev` branch for development and target pull requests at `dev` for normal
contributions. Maintainers merge `dev` into `main` when ready to release. `main`
requires passing checks and a pull request. Each successful main update publishes
a patch release and Docker images automatically; do not push work in progress there.

Install the project with `python -m pip install -e ".[test]"`. Install FFmpeg to
run the integration tests, then run `pytest`. Use the generated demo library for
development; never use your only copy of a music collection as a test fixture.

Keep the browser UI dependency-free and accessible. For metadata changes, add a
real audio-file regression test covering write, read-back, and preservation of
unrelated tags. Test unsupported inputs and optimistic concurrency failures.
Avoid adding external network calls to library browsing or manual tag editing.

The container must run as a non-root user and retain its single-process model.
Update the README when changing configuration, supported formats, or recovery.

Open an issue before a substantial feature or format expansion. Do not include
private music, credentials, personal file paths, or database/backups in issues.
