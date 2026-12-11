# syntax=docker/dockerfile:1
# Development OpenID Provider (local runs and E2E tests only). NEVER deploy this image.
#
#   docker build -t kbt-dev-idp:dev tools/dev-idp
#   docker build --secret id=extra_ca,src=/path/to/ca.crt -t kbt-dev-idp:dev tools/dev-idp
#
# It refuses to start unless DEV_IDP_ENABLED=true and APP_ENV is local or test.

ARG PYTHON_IMAGE=python:3.13.18-slim

FROM ${PYTHON_IMAGE} AS deps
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
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
    uv sync --frozen --no-dev --no-install-project

FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:${PATH}
RUN groupadd --system --gid 10001 idp \
    && useradd --system --uid 10001 --gid idp --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin idp
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
COPY dev_idp.py ./
USER 10001:10001
EXPOSE 9000
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:9000/.well-known/openid-configuration', timeout=4).status == 200 else 1)"]
# Access logs are off: authorization requests carry state/nonce values in the query string.
CMD ["uvicorn", "--factory", "dev_idp:create_app", "--host", "0.0.0.0", "--port", "9000", \
     "--no-server-header", "--no-access-log"]
