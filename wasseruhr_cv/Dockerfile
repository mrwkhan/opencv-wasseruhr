# Wasseruhr-CV – Home Assistant add-on and standalone Docker service.
#
# Base deliberately python:3.12-slim (Debian, glibc) instead of the Alpine base of
# HA: opencv-python-headless and numpy ship ready-made wheels for aarch64 and
# amd64, so nothing is compiled on the Home Assistant Green.
#
# Hardening follows BSI IT-Grundschutz SYS.1.6 (see SECURITY.md):
# - Docker Official Image, pinned to version AND digest (A6). Dependabot proposes
#   new patch versions and digests, CI builds, tests and scans them (A13, A14).
#   Debian security updates released after the base image are installed at build
#   time, so every build is current even before Docker rebuilds the base image.
# - The service runs without root (A17, A18): start.py hands /data over to the
#   service user and gives up root before the service touches any data.
# - No setuid programs, no pip and no remote access in the image (A16).
ARG BUILD_FROM
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# Passed by the Home Assistant Supervisor and the CI; empty for Docker Compose
ARG BUILD_VERSION
LABEL org.opencontainers.image.title="Wasseruhr-CV" \
      org.opencontainers.image.description="Reads a water meter with OpenCV template matching and writes the reading to Home Assistant" \
      org.opencontainers.image.source="https://github.com/mrwkhan/opencv-wasseruhr" \
      org.opencontainers.image.documentation="https://github.com/mrwkhan/opencv-wasseruhr/blob/main/SECURITY.md" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.base.name="docker.io/library/python:3.12.16-slim-trixie"

# The service only decodes still images. OPENCV_VIDEOIO_PRIORITY_FFMPEG=0 switches
# off the video backend ffmpeg that the OpenCV wheel bundles: no OpenCV call can
# reach it (see .github/grype.yaml).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    MODEL_DIR=/opt/wasseruhr/model \
    OPENCV_IO_MAX_IMAGE_PIXELS=25000000 \
    OPENCV_VIDEOIO_PRIORITY_FFMPEG=0

WORKDIR /opt/wasseruhr

COPY requirements.txt .
# Current Debian security updates first. Packages pinned in requirements.txt;
# afterwards pip itself is removed (not needed at runtime). Service user without
# login and home directory. setuid and setgid bits are removed from all programs
# (su, mount, passwd …).
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && pip install -r requirements.txt \
    && pip uninstall --yes pip \
    && groupadd --system --gid 10001 wasseruhr \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
       --shell /usr/sbin/nologin wasseruhr \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +

# Code and bundled model belong to root and are read-only for the service user
COPY app ./app
COPY start.py .

# Bundled initial model (images/, templates/): copied into an empty /data on the
# very first start, never over data that was already learned.
COPY model ./model

# 8099: ingress/internal (always), 8080: HTTP and 8443: HTTPS for the local network (optional)
EXPOSE 8099 8080 8443
# Without a shell: works with the AppArmor profile (apparmor.txt) and read-only file systems
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8099'), timeout=4).status == 200 else 1)"]

# Starts as root only to hand over /data, then runs as the service user (start.py)
CMD ["python", "start.py"]
