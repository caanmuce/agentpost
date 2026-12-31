FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENTPOST_DATA_DIR=/data \
    AGENTPOST_HOST=0.0.0.0 \
    AGENTPOST_PORT=8765

ARG UID=1000
ARG GID=1000

RUN groupadd --gid "${GID}" agentpost \
    && useradd --uid "${UID}" --gid "${GID}" --create-home --shell /bin/bash agentpost \
    && mkdir -p /data/credentials /data/profiles /app \
    && chmod 700 /data/credentials /data/profiles \
    && chown -R agentpost:agentpost /data /app

WORKDIR /app

COPY pyproject.toml README.md LICENSE LICENSE-NOTICE.md alembic.ini ./
COPY src ./src

# Slim API-only install (Playwright desktop extra intentionally excluded)
RUN pip install --no-cache-dir .

USER agentpost

EXPOSE 8765
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3)"

CMD ["agentpost", "serve"]
