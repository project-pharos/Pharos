# Pharos as a container image. Build from the top of the source tree:
#   docker build -f packaging/docker/Dockerfile -t ghcr.io/project-pharos/pharos .
FROM debian:trixie-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-serial tzdata \
 && rm -rf /var/lib/apt/lists/*

# the same layout as the Debian package
WORKDIR /opt/pharos
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY LICENSES LICENSES
COPY firmware firmware
COPY webui webui
COPY src/pharos pharos

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PHAROS_CONTAINER=1
VOLUME /var/lib/pharos
EXPOSE 8788

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8788/api/health', timeout=4)"]

ENTRYPOINT ["python3", "-m", "pharos"]
CMD ["serve"]
