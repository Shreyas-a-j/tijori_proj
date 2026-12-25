# Tijori-lite image. One image runs the proxy (default) or the mock provider.
#
#   docker build -t tijori-lite:local .
#   docker run --rm -p 8080:8080 tijori-lite:local
#   docker run --rm -p 9000:9000 tijori-lite:local python -m mock_provider --port 9000
#
# No model is downloaded in the default build. Set INSTALL_NEURAL=1 to add the
# optional neural detector extras (needs network access at build time).
FROM python:3.11-slim

ARG INSTALL_NEURAL=0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Non-root user. Fixed uid/gid so a mounted volume keeps working.
RUN groupadd --system --gid 10001 tijori \
    && useradd --system --uid 10001 --gid tijori \
       --create-home --home-dir /home/tijori --shell /usr/sbin/nologin tijori

WORKDIR /app

# Copy the source first; install afterwards so the layer order is clear.
COPY pyproject.toml /app/pyproject.toml
COPY tijori_lite /app/tijori_lite
COPY eval /app/eval
COPY scripts /app/scripts
# P1: when the mock provider lands at the repo root, add
#   COPY mock_provider.py /app/mock_provider.py
# so `python -m mock_provider --port 9000` works from this image.

RUN pip install --no-cache-dir . \
    && if [ "$INSTALL_NEURAL" = "1" ]; then \
         pip install --no-cache-dir ".[neural]"; \
       fi

# Audit DB and keys file live here. A named volume is mounted over it.
RUN mkdir -p /data /config \
    && chown -R tijori:tijori /data /config /app

USER tijori

ENV TIJORI_HOST=0.0.0.0 \
    TIJORI_PORT=8080 \
    TIJORI_AUDIT_DB=/data/audit.db \
    TIJORI_KEYS_FILE=/data/keys.json \
    TIJORI_POLICY_PATH=/config/policy.json

EXPOSE 8080
EXPOSE 9000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import os,socket; socket.create_connection(('127.0.0.1', int(os.environ.get('TIJORI_PORT', '8080'))), 2).close()"]

# The proxy. The mock provider uses the same image with an explicit command.
CMD ["python", "-m", "tijori_lite.app"]
