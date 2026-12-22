#!/bin/bash
# AI OS Simple Build Script
# Creates ISO without live-build Docker issues
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${PROJECT_ROOT}/build-simple"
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

# Check if running on Linux (required for debootstrap/chroot)
if [[ "$(uname -s)" != "Linux" ]]; then
    error "This script must run on Linux (not macOS). Use a Linux VM or Docker with proper setup."
    error "On macOS, use: docker run --rm -it --privileged -v ${PROJECT_ROOT}:/workspace debian:trixie /workspace/scripts/build-simple.sh"
    exit 1
fi

log "AI OS Simple Build Starting..."
log "Project: ${PROJECT_ROOT}"
log "Output: ${OUTPUT_DIR}/${ISO_NAME}"

# Clean and create build dir
rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}" "${OUTPUT_DIR}"

ROOTFS="${BUILD_DIR}/rootfs"
BOOT_DIR="${BUILD_DIR}/boot"
ISO_DIR="${BUILD_DIR}/iso"

mkdir -p "${ROOTFS}" "${BOOT_DIR}" "${ISO_DIR}/boot/grub" "${ISO_DIR}/live"

# ──────────────────────────────────────────────
# 1. Bootstrap Debian base system
# ──────────────────────────────────────────────
log "Bootstrapping Debian Trixie base system..."
debootstrap --arch=amd64 --variant=minbase --include=systemd,dbus,ca-certificates,tar,apt \
    trixie "${ROOTFS}" http://deb.debian.org/debian/

# ──────────────────────────────────────────────
# 2. Configure apt sources
# ──────────────────────────────────────────────
log "Configuring apt sources..."
cat > "${ROOTFS}/etc/apt/sources.list" <<'EOF'
deb http://deb.debian.org/debian trixie main contrib non-free non-free-firmware
deb http://deb.debian.org/debian trixie-updates main contrib non-free non-free-firmware
deb http://security.debian.org/debian-security trixie-security main contrib non-free non-free-firmware
EOF

# ──────────────────────────────────────────────
# 3. Mount pseudo filesystems for chroot
# ──────────────────────────────────────────────
mount -t proc proc "${ROOTFS}/proc"
mount -t sysfs sys "${ROOTFS}/sys"
mount -o bind /dev "${ROOTFS}/dev"
mount -o bind /dev/pts "${ROOTFS}/dev/pts"
mount -o bind /run "${ROOTFS}/run"

cleanup_mounts() {
    log "Cleaning up mounts..."
    umount -R "${ROOTFS}" 2>/dev/null || true
}
trap cleanup_mounts EXIT

# ──────────────────────────────────────────────
# 4. Install packages in chroot
# ──────────────────────────────────────────────
log "Installing packages in chroot..."

# Read package list
PACKAGES=$(cat "${PROJECT_ROOT}/config/package-lists/aios.list.chroot" | grep -v '^#' | grep -v '^$' | tr '\n' ' ')

chroot "${ROOTFS}" /bin/bash -c "
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends ${PACKAGES}
    apt-get clean
    rm -rf /var/lib/apt/lists/*
"

# ──────────────────────────────────────────────
# 5. Run setup hooks
# ──────────────────────────────────────────────
log "Running setup hooks..."

# Copy hooks and run them
for hook in "${PROJECT_ROOT}/config/hooks"/*.chroot; do
    if [[ -f "$hook" && -x "$hook" ]]; then
        log "Running hook: $(basename $hook)"
        cp "$hook" "${ROOTFS}/tmp/$(basename $hook)"
        chroot "${ROOTFS}" /bin/bash "/tmp/$(basename $hook)"
        rm "${ROOTFS}/tmp/$(basename $hook)"
    fi
done

# Copy includes.chroot overlay
log "Applying includes.chroot overlay..."
rsync -a "${PROJECT_ROOT}/config/includes.chroot/" "${ROOTFS}/"

# ──────────────────────────────────────────────
# 6. Configure kernel and initramfs
# ──────────────────────────────────────────────
log "Configuring kernel and initramfs..."

KERNEL_VERSION=$(ls "${ROOTFS}/boot/vmlinuz-"* | head -1 | sed 's/.*vmlinuz-//')
log "Kernel version: ${KERNEL_VERSION}"

# Copy kernel and initrd to ISO boot
cp "${ROOTFS}/boot/vmlinuz-${KERNEL_VERSION}" "${ISO_DIR}/live/vmlinuz"
cp "${ROOTFS}/boot/initrd.img-${KERNEL_VERSION}" "${ISO_DIR}/live/initrd.img"

# ──────────────────────────────────────────────
# 7. Create squashfs filesystem
# ──────────────────────────────────────────────
log "Creating squashfs filesystem..."
mksquashfs "${ROOTFS}" "${ISO_DIR}/live/filesystem.squashfs" \
    -comp zstd -Xcompression-level 19 -noappend -e boot

# ──────────────────────────────────────────────
# 8. Create GRUB config
# ──────────────────────────────────────────────
log "Creating GRUB configuration..."
cat > "${ISO_DIR}/boot/grub/grub.cfg" <<'EOF'
set timeout=10
set default=0

insmod all_video
insmod gfxterm
set gfxmode=auto
terminal_output gfxterm

set color_normal=white/black
set color_highlight=black/light-green

menuentry "AI OS Live" {
    linux /live/vmlinuz boot=live components quiet splash nouveau.modeset=0 i915.enable_psr=0
    initrd /live/initrd.img
}

menuentry "AI OS Live (Failsafe)" {
    linux /live/vmlinuz boot=live components memtest noapic noapm nodma nomce nolapic nomodeset nosmp nosplash vga=normal
    initrd /live/initrd.img
}

submenu "Advanced Options" {
    menuentry "AI OS Live (Debug)" {
        linux /live/vmlinuz boot=live components debug
        initrd /live/initrd.img
    }
    menuentry "AI OS Live (No Splash)" {
        linux /live/vmlinuz boot=live components
        initrd /live/initrd.img
    }
}
EOF

# ──────────────────────────────────────────────
# 9. Build ISO with xorriso
# ──────────────────────────────────────────────
log "Building ISO image..."

xorriso -as mkisofs \
    -iso-level 3 \
    -full-iso9660-filenames \
    -volid "AI_OS_$(date +%Y%m%d)" \
    -appid "AI OS" \
    -publisher "AI OS Project" \
    -preparer "AI OS Build" \
    -eltorito-boot boot/grub/i386-pc/eltorito.img \
    -eltorito-catalog boot/grub/boot.cat \
    -no-emul-boot \
    -boot-load-size 4 \
    -boot-info-table \
    --eltorito-alt-boot \
    -e boot/grub/efi.img \
    -no-emul-boot \
    -isohybrid-gpt-basdat \
    -output "${OUTPUT_DIR}/${ISO_NAME}" \
    "${ISO_DIR}"

# ──────────────────────────────────────────────
# 10. Generate checksums
# ──────────────────────────────────────────────
log "Generating checksums..."
cd "${OUTPUT_DIR}"
sha256sum "${ISO_NAME}" > "${ISO_NAME}.sha256"
sha512sum "${ISO_NAME}" > "${ISO_NAME}.sha512"

success "Build complete!"
echo "ISO: ${OUTPUT_DIR}/${ISO_NAME}"
echo "SHA256: $(cat ${ISO_NAME}.sha256)"
ls -lh "${OUTPUT_DIR}/${ISO_NAME}"