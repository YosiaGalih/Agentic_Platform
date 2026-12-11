# syntax=docker/dockerfile:1
# KOPI BUKA TUTUP - AI Creative Office: API image (FastAPI + Alembic migrations + admin CLI).
#
# Build from the repository root:
#   docker build -t kbt-api:dev backend
# Behind a TLS-intercepting proxy, pass its CA bundle as a BuildKit secret (it never lands in an
# image layer):
#   docker build --secret id=extra_ca,src=/path/to/ca.crt -t kbt-api:dev backend
#
# The image contains no secrets and no .env file. Runtime secrets are files mounted at
# KBT_SECRETS_DIR (see docker-compose.yml and docs/runbooks/SECRET_MANAGEMENT.md).

ARG PYTHON_IMAGE=python:3.13.18-slim

# ---------------------------------------------------------------- dependencies (build only)
FROM ${PYTHON_IMAGE} AS deps
# uv is installed from PyPI with pinned hashes (manylinux x86_64, aarch64 2_17 and 2_28 wheels).
ARG UV_VERSION=0.11.32
ARG UV_SHA256_X86_64=3da76cd4e2697de30928b8a8524bd39183ac1e08cb7e72833807c022b7cba6c4
ARG UV_SHA256_AARCH64_2_17=125c142363d0842c8506a057da56bae182e2aa3957344f57dd9ef20ea10f06b0
ARG UV_SHA256_AARCH64_2_28=be0799f1ad70c755d10de5aaf46af94199d4f16a992f90278f2662350cd3f4fe
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    printf 'uv==%s --hash=sha256:%s --hash=sha256:%s --hash=sha256:%s\n' \
        "$UV_VERSION" "$UV_SHA256_X86_64" "$UV_SHA256_AARCH64_2_17" "$UV_SHA256_AARCH64_2_28" \
        > /tmp/uv-requirements.txt \
    && pip install --no-deps --require-hashes -r /tmp/uv-requirements.txt
COPY pyproject.toml uv.lock .python-version ./
# --frozen: install exactly uv.lock (hash-checked); --no-dev: no test/lint tooling in the image.
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    uv sync --frozen --no-dev --no-install-project

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:${PATH} \
    KBT_SECRETS_DIR=/run/secrets
RUN groupadd --system --gid 10001 kbt \
    && useradd --system --uid 10001 --gid kbt --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin kbt
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
# Application files stay owned by root: the runtime user can read but not modify them.
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]
# Proxy headers (X-Forwarded-For/Proto) are honoured only from FORWARDED_ALLOW_IPS (uvicorn reads
# the variable); set it to the edge proxy's network. The default trusts loopback only.
# uvicorn's own access log is disabled in app/core/logging.py (it would include query strings).
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--no-server-header", "--no-date-header", "--timeout-graceful-shutdown", "20"]
