#!/bin/bash
# AI OS Build Script
# Runs live-build in Docker to produce aios.iso
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${PROJECT_ROOT}/build"
OUTPUT_DIR="${PROJECT_ROOT}/output"
ISO_NAME="aios-$(date +%Y%m%d-%H%M).iso"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log() { echo -e "${BLUE}[BUILD]${NC} $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*" >&2; }
success() { echo -e "${GREEN}[OK]${NC} $*"; }

# Check Docker
if ! command -v docker &>/dev/null; then
    error "Docker not found. Install Docker first."
    exit 1
fi

if ! docker info &>/dev/null; then
    error "Docker daemon not running. Start Docker first."
    exit 1
fi

log "AI OS Build Starting..."
log "Project: ${PROJECT_ROOT}"
log "Output: ${OUTPUT_DIR}/${ISO_NAME}"

# Clean previous build
if [[ -d "${BUILD_DIR}" ]]; then
    log "Cleaning previous build..."
    rm -rf "${BUILD_DIR}" 2>/dev/null || sudo rm -rf "${BUILD_DIR}"
fi

mkdir -p "${BUILD_DIR}" "${OUTPUT_DIR}"

# Copy config to build dir
log "Preparing build environment..."
cp -r "${PROJECT_ROOT}/config" "${BUILD_DIR}/"
cp -r "${PROJECT_ROOT}/src" "${BUILD_DIR}/config/includes.chroot/opt/aios/src"
chmod +x "${BUILD_DIR}/config/bootstrap"

# Create Dockerfile for build environment
cat > "${BUILD_DIR}/Dockerfile.build" <<'DOCKER_EOF'
FROM debian:trixie

ENV DEBIAN_FRONTEND=noninteractive
ENV LC_ALL=C.UTF-8
ENV LANG=C.UTF-8

# Install live-build and dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    live-build \
    debootstrap \
    squashfs-tools \
    xorriso \
    isolinux \
    syslinux-efi \
    grub-efi-amd64 \
    grub-efi-amd64-signed \
    shim-signed \
    dosfstools \
    mtools \
    zstd \
    curl \
    ca-certificates \
    gnupg \
    tar \
    dpkg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
DOCKER_EOF

# Build Docker image (force amd64 for live-build)
log "Building Docker build environment (linux/amd64)..."
docker build --platform linux/amd64 -t aios-build-env "${BUILD_DIR}" -f "${BUILD_DIR}/Dockerfile.build"

# Run live-build in container
log "Running live-build (this takes 15-30 minutes)..."
docker run --rm --privileged --platform linux/amd64 \
    --security-opt seccomp=unconfined \
    --cap-add=ALL \
    --cgroupns=host \
    -v /dev:/dev \
    -v /sys:/sys \
    -v /proc:/proc \
    -e DEBOOTSTRAP_EXTRACTOR=dpkg-deb \
    --tmpfs /build/config/chroot:exec,size=4G,mode=1777 \
    --tmpfs /build/config/cache:exec,size=2G,mode=1777 \
    -v "${BUILD_DIR}/config:/build/config" \
    -v "${BUILD_DIR}/output:/build/output" \
    aios-build-env \
    bash -c "
        set -e
        cd /build/config
        lb clean --purge 2>/dev/null || true
        lb config noauto \
            --architectures amd64 \
            --distribution trixie \
            --debian-installer live \
            --debian-installer-gui false \
            --archive-areas 'main contrib non-free non-free-firmware' \
            --apt-indices false \
            --apt-recommends false \
            --apt-secure true \
            --apt-source-archives false \
            --backports false \
            --binary-filesystem ext4 \
            --binary-images iso-hybrid \
            --bootappend-live 'boot=live components quiet splash nouveau.modeset=0 i915.enable_psr=0' \
            --bootappend-live-failsafe 'boot=live components memtest noapic noapm nodma nomce nolapic nomodeset nosmp nosplash vga=normal' \
            --bootloader grub-efi \
            --cache false \
            --cache-indices false \
            --cache-packages false \
            --chroot-filesystem squashfs \
            --debootstrap-options '--variant=minbase --include=systemd,dbus,ca-certificates,tar' \
            --mirror-bootstrap 'http://deb.debian.org/debian/' \
            --mirror-chroot-security 'http://security.debian.org/debian-security/' \
            --mirror-binary 'http://deb.debian.org/debian/' \
            --mirror-binary-security 'http://security.debian.org/debian-security/' \
            --firmware-binary true \
            --firmware-chroot true \
            --image-name aios \
            --initramfs live-boot \
            --iso-application 'AI OS' \
            --iso-publisher 'AI OS Project' \
            --iso-volume 'AI_OS_$(date +%Y%m%d)' \
            --linux-flavours amd64 \
            --linux-packages 'linux-image-amd64 linux-headers-amd64' \
            --memtest none \
            --mode debian \
            --parent-archive-areas 'main contrib non-free non-free-firmware' \
            --parent-distribution trixie \
            --parent-mirror-bootstrap 'http://deb.debian.org/debian/' \
            --parent-mirror-chroot-security 'http://security.debian.org/debian-security/' \
            --parent-mirror-binary 'http://deb.debian.org/debian/' \
            --parent-mirror-binary-security 'http://security.debian.org/debian-security/' \
            --security true \
            --source false \
            --system live \
            --uefi-secure-boot enable \
            --updates true \
            --verbose
        lb build
        mkdir -p /build/output
        cp -v *.iso /build/output/ 2>/dev/null || true
        cp -v *.iso.zsync /build/output/ 2>/dev/null || true
        cp -v *.contents /build/output/ 2>/dev/null || true
        cp -v *.packages /build/output/ 2>/dev/null || true
    "

# Find and copy ISO
ISO_FILE=$(find "${BUILD_DIR}" -name "*.iso" -type f | head -1)
if [[ -n "${ISO_FILE}" && -f "${ISO_FILE}" ]]; then
    cp "${ISO_FILE}" "${OUTPUT_DIR}/${ISO_NAME}"
    success "ISO created: ${OUTPUT_DIR}/${ISO_NAME}"
    ls -lh "${OUTPUT_DIR}/${ISO_NAME}"
else
    error "ISO not found in build output"
    find "${BUILD_DIR}" -name "*.iso" -type f
    exit 1
fi

# Generate checksums
log "Generating checksums..."
cd "${OUTPUT_DIR}"
sha256sum "${ISO_NAME}" > "${ISO_NAME}.sha256"
sha512sum "${ISO_NAME}" > "${ISO_NAME}.sha512"
cat "${ISO_NAME}.sha256"

success "Build complete!"
echo "ISO: ${OUTPUT_DIR}/${ISO_NAME}"
echo "SHA256: $(cat ${ISO_NAME}.sha256)"