# syntax=docker/dockerfile:1
ARG ROCKY_IMAGE=rockylinux/rockylinux:10.2-minimal
FROM ${ROCKY_IMAGE} AS builder
RUN microdnf -y update && microdnf -y install python3 python3-pip ca-certificates && microdnf clean all
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN python3.12 -m pip wheel --no-cache-dir --wheel-dir /wheels . && \
    python3.12 -m venv /opt/venv && \
    /opt/venv/bin/python -m pip install --no-cache-dir --upgrade 'pip>=26.2,<27' 'setuptools>=84.1.0' && \
    /opt/venv/bin/pip install --no-index --find-links=/wheels tui-platform && \
    /opt/venv/bin/pip check && /opt/venv/bin/harbor-tui --help && \
    /opt/venv/bin/python -m pip uninstall --yes pip && \
    /opt/venv/bin/python -c "import importlib.util; assert importlib.util.find_spec('pip') is None, 'pip must not ship in runtime'"

FROM ${ROCKY_IMAGE} AS runtime
# Optional desktop tools; headless builds can disable them.
ARG INSTALL_CLIPBOARD=false
RUN microdnf -y update && microdnf -y install python3 ca-certificates && microdnf clean all && \
    mkdir -p /home/harbor /downloads && chown 2000:2000 /home/harbor /downloads
RUN if [ "$INSTALL_CLIPBOARD" = "true" ]; then microdnf -y install epel-release && microdnf -y install wl-clipboard xclip && microdnf clean all; fi
COPY --from=builder /opt/venv /opt/venv
ENV HOME=/home/harbor PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HARBOR_DOWNLOAD_DIR=/downloads
USER 2000:2000
WORKDIR /downloads
ENTRYPOINT ["harbor-tui"]
CMD ["--help"]
