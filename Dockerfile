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
RUN pip install --no-cache-dir . \
    && groupadd --gid 1000 tagsmith \
    && useradd --uid 1000 --gid 1000 --no-create-home tagsmith \
    && mkdir -p /music /data \
    && chown tagsmith:tagsmith /data

USER 1000:1000
EXPOSE 8340
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('TAGSMITH_PORT','8340')+'/api/health',timeout=3)" || exit 1
ENTRYPOINT ["tagsmith"]
