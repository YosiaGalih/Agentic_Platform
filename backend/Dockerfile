# syntax=docker/dockerfile:1
# KOPI BUKA TUTUP - AI Creative Office: API image (FastAPI + Alembic migrations + admin CLI) and, as the
# target "sandbox", the media sandbox image (ffprobe/FFmpeg for untrusted media, docs/phase-2/DESIGN.md section 4).
#
# Build from the repository root:
#   docker build -t kbt-api:dev backend
#   docker build --target sandbox -t kbt-media-sandbox:dev backend
# Behind a TLS-intercepting proxy, pass its CA bundle as a BuildKit secret (it never lands in an
# image layer):
#   docker build --secret id=extra_ca,src=/path/to/ca.crt -t kbt-api:dev backend
#
# The image contains no secrets and no .env file. Runtime secrets are files mounted at
# KBT_SECRETS_DIR (see docker-compose.yml and docs/runbooks/SECRET_MANAGEMENT.md).

ARG PYTHON_IMAGE=python:3.13.18-slim
# Static ffmpeg/ffprobe 9.1 (multi-arch index digest; the binaries are fully static, so they run on Debian slim).
ARG FFMPEG_IMAGE=mwader/static-ffmpeg:9.1@sha256:dd09509d8c2152bfa601c8c20e3dd166bde906d37951b9f7e8bbd922267f5ac9

# ---------------------------------------------------------------- ffmpeg binaries (sandbox only)
FROM ${FFMPEG_IMAGE} AS ffmpeg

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

# ---------------------------------------------------------------- media sandbox dependencies (build only)
# The sandbox imports pydantic, the standard library and, in the process that draws scenes, skia-python
# (tests/unit/test_sandbox_imports.py), so its venv holds these and the packages pydantic needs, at the versions and
# hashes uv.lock pins: no database driver, cloud SDK or HTTP client in the process that reads untrusted media.
# relink_skia.py then takes the graphics drivers off the list of what skia-python loads (ADR-026): the image needs no
# Mesa and no apt package.
FROM deps AS sandbox-deps
COPY docker/relink_skia.py /src/docker/
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    uv export --frozen --no-dev --group scene --no-emit-project --no-header --no-annotate --output-file /tmp/locked.txt \
    && awk '/^[^ #]/ { keep = ($1 ~ /^(annotated-types|pydantic|pydantic-core|skia-python|typing-extensions|typing-inspection)==/) } keep' \
        /tmp/locked.txt > /tmp/sandbox-requirements.txt \
    && rm -rf /opt/venv \
    && uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --no-deps --require-hashes -r /tmp/sandbox-requirements.txt \
    && /opt/venv/bin/python docker/relink_skia.py /opt/venv/lib/python3.13/site-packages

# ---------------------------------------------------------------- media sandbox (--target sandbox)
# Runs as a user of its own: RLIMIT_NPROC counts processes per user, and no other service is uid 10100. The spool
# belongs to root and the group kbt-media-spool (10100), which the media worker joins: setgid keeps new entries in
# that group, and the sticky bit stops either side from renaming or removing the other's entries (both images
# create it alike, whichever first mounts the volume; app/domains/media/spool.py has the whole layout). Only the
# sandbox package is copied: it imports nothing else from the application.
FROM ${PYTHON_IMAGE} AS sandbox
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:${PATH} \
    MEDIA_SPOOL_DIR=/spool \
    SANDBOX_HEARTBEAT_FILE=/spool/sandbox-heartbeat
RUN groupadd --system --gid 10100 kbt-media-spool \
    && useradd --system --uid 10100 --gid 10100 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin kbt-sandbox \
    && mkdir -p /spool/jobs && chown root:10100 /spool /spool/jobs && chmod 3770 /spool /spool/jobs
COPY --from=sandbox-deps /opt/venv /opt/venv
COPY --from=ffmpeg /ffmpeg /ffprobe /usr/local/bin/
WORKDIR /app
COPY app/__init__.py ./app/
COPY app/media_sandbox ./app/media_sandbox
# Fails the build if the package needs anything the image does not have, or if skia-python cannot draw on this
# processor.
RUN python -c "import app.media_sandbox.runner, app.media_sandbox.selfcheck as check; assert check.draws()"
USER 10100:10100
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import os, sys, time; sys.exit(0 if time.time() - os.path.getmtime(os.environ['SANDBOX_HEARTBEAT_FILE']) < 30 else 1)"]
CMD ["python", "-m", "app.media_sandbox.runner"]

# ---------------------------------------------------------------- runtime (default target: the API image)
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:${PATH} \
    KBT_SECRETS_DIR=/run/secrets
# The media worker runs this image with the supplementary group kbt-media-spool (compose: group_add 10100).
RUN groupadd --system --gid 10001 kbt \
    && useradd --system --uid 10001 --gid kbt --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin kbt \
    && groupadd --system --gid 10100 kbt-media-spool \
    && mkdir -p /spool/jobs && chown root:10100 /spool /spool/jobs && chmod 3770 /spool /spool/jobs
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
