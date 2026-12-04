FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TAGSMITH_MUSIC=/music \
    TAGSMITH_DATA=/data \
    TAGSMITH_HOST=0.0.0.0 \
    TAGSMITH_PORT=8340

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
ARG TAGSMITH_VERSION=0.1.0.dev0
LABEL org.opencontainers.image.source="https://github.com/joaopat98/tagsmith" \
      org.opencontainers.image.description="Self-hosted browser-based music tag editor" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${TAGSMITH_VERSION}"
RUN python -c "import os; from pathlib import Path; Path('src/tagsmith/_version.py').write_text('__version__ = ' + repr(os.environ['TAGSMITH_VERSION']) + '\n')" \
    && pip install --no-cache-dir . \
    && groupadd --gid 1000 tagsmith \
    && useradd --uid 1000 --gid 1000 --no-create-home tagsmith \
    && mkdir -p /music /data \
    && chown tagsmith:tagsmith /data

USER 1000:1000
EXPOSE 8340
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('TAGSMITH_PORT','8340')+'/api/health',timeout=3)" || exit 1
ENTRYPOINT ["tagsmith"]
