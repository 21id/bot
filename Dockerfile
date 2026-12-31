# Multi-stage build: dependencies are installed into a virtualenv in the
# build stage and copied as-is into a slim runtime stage without compilers.
# Pinned to linux/amd64 as the production target.
# The base image is pinned by digest; Dependabot updates it.
FROM --platform=linux/amd64 ghcr.io/astral-sh/uv:0.12.5@sha256:e85be844203885286c60ffad8a858d48afb6c5a5c237ca0e67f12e74b8f174b1 AS uv

FROM --platform=linux/amd64 python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS build-image

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Installs exactly what uv.lock records, checked against its hashes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

FROM --platform=linux/amd64 python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS run-image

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
