# Multi-stage non-root container for Ai-earn Cloud API and Cloud Worker (PR #107).
# Local desktop/SQLite mode remains independent and stdlib-only.

FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements-postgres.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-postgres.txt -r requirements-cloud.txt


FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    AI_EARN_CLOUD_HOST="0.0.0.0" \
    PORT="8000"

RUN groupadd --gid 10001 ai_earn \
    && useradd --uid 10001 --gid 10001 --home-dir /app --shell /usr/sbin/nologin ai_earn \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 ai_earn ./ai_earn
COPY --chown=10001:10001 dashboard ./dashboard
COPY --chown=10001:10001 tools ./tools

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3); assert r.status == 200"]

CMD ["python", "-m", "ai_earn.cloud_api", "serve"]
