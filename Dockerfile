# Multi-stage build: dependencies are installed into a virtualenv in the
# build stage and copied as-is into a slim runtime stage without compilers.
# Pinned to linux/amd64 as the production target.
# The base image is pinned by digest; Dependabot updates it.
FROM --platform=linux/amd64 ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM --platform=linux/amd64 python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build-image

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Installs exactly what uv.lock records, checked against its hashes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

FROM --platform=linux/amd64 python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS run-image

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

# Apply Debian security fixes even if the base image lags.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

# Base image's system pip and setuptools aren't used at runtime (app runs from /opt/venv),
# and pip vendors an old certifi (listed in its bom.cdx.json SBOM) - removing them entirely
RUN rm -rf /usr/local/lib/python3.14/site-packages/pip \
    /usr/local/lib/python3.14/site-packages/pip-*.dist-info \
    /usr/local/lib/python3.14/site-packages/setuptools* \
    /usr/local/lib/python3.14/site-packages/pkg_resources \
    /usr/local/lib/python3.14/site-packages/_distutils_hack \
    /usr/local/lib/python3.14/site-packages/distutils-precedence.pth \
    /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.14

# Unprivileged user; uid is fixed so volume/k8s securityContext can rely on it
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /home/app --shell /usr/sbin/nologin app \
 && mkdir -p /home/app \
 && chown app:app /home/app

COPY --from=build-image /opt/venv /opt/venv

WORKDIR /home/app

COPY --chown=app:app ./app/ ./app/

USER app

EXPOSE 8080

CMD ["python3", "-m", "app"]
