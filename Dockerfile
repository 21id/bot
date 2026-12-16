# Multi-stage build: dependencies are installed into a virtualenv in the
# build stage and copied as-is into a slim runtime stage without compilers.
# Pinned to linux/amd64 as the production target.
# For reproducible builds, pin the base image by digest, e.g.:
# FROM --platform=linux/amd64 python:3.14-slim-trixie@sha256:<digest>
FROM --platform=linux/amd64 python:3.15-slim-trixie AS build-image

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# pip >= 26.2.2 drops the compromised emSign CA (eMudhra incident, Oct 2026).
# Installed from a hash-pinned wheel, so the old pip's CA bundle isn't trusted.
RUN pip install "pip @ https://files.pythonhosted.org/packages/3f/06/3e4420302363fbb71be3c7f35ce042f54bfca330e3e66b3a2e3c4cca579f/pip-26.2.2-py3-none-any.whl#sha256=fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70"

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip
# ^ pip isn't needed at runtime, and its vendored deps (bom.cdx.json) get flagged

FROM --platform=linux/amd64 python:3.15-slim-trixie AS run-image

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

# Refresh the CA bundle and apply Debian security fixes even if the base image lags.
RUN apt-get update \
 && apt-get install -y --no-install-recommends --only-upgrade \
    ca-certificates libssl3t64 libzstd1 login.defs openssl openssl-provider-legacy passwd \
 && rm -rf /var/lib/apt/lists/*

# Base image's system pip isn't used at runtime (app runs from /opt/venv), and it
# vendors an old certifi (listed in its bom.cdx.json SBOM) - removing it entirely
RUN rm -rf /usr/local/lib/python3.14/site-packages/pip \
    /usr/local/lib/python3.14/site-packages/pip-*.dist-info \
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
