FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df AS base

FROM base AS open-ontologies
WORKDIR /build
COPY scripts/install_open_ontologies.py scripts/
COPY third_party/open-ontologies/ third_party/open-ontologies/
RUN --mount=type=secret,id=pip_ca,target=/etc/ssl/certs/ca-certificates.crt \
    python scripts/install_open_ontologies.py --prefix /opt/open-ontologies

FROM base AS build
WORKDIR /build
COPY requirements.lock .
# Verify every dependency before the offline build and runtime install.
RUN --mount=type=secret,id=pip_ca,target=/etc/ssl/certs/ca-certificates.crt \
    python -m pip download --require-hashes --only-binary=:all: --dest /wheels -r requirements.lock
COPY pyproject.toml .
COPY src/ src/
RUN python -m pip wheel --no-index --find-links=/wheels --no-deps --wheel-dir=/wheels . \
    && python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-index --find-links=/wheels 'azure-ontology-fusion[azure,postgres]' \
    && /opt/venv/bin/pip check

FROM base AS runtime
ENV PATH="/opt/venv/bin:/opt/open-ontologies/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FUSION_ONTOLOGY_DIR=/app/ontology/release
WORKDIR /app
# pyodbc loads the system driver manager even when listing available drivers.
RUN --mount=type=secret,id=pip_ca,target=/etc/ssl/certs/ca-certificates.crt,mode=0444 \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends libodbc2 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 fusion \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin fusion \
    && mkdir -p /app/ontology/release /app/scripts
COPY --from=build /opt/venv /opt/venv
COPY --from=open-ontologies /opt/open-ontologies /opt/open-ontologies
COPY --chmod=0444 scripts/check_azure_readiness.py /app/scripts/check_azure_readiness.py
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).close()"]
CMD ["ontology-fusion", "--project", "/app", "--data", "/tmp/fusion", "--live", "serve", "--host", "0.0.0.0", "--port", "8000"]
