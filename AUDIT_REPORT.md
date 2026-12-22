# AI OS Build System — Full Audit Report

**Generated:** 2026-12-22  
**Project Root:** `/Users/aleksei/Documents/aios-build`  
**Target Hardware:** Acer Nitro V15 (i5-13420H, 16GB DDR5, RTX 3050 6GB, Intel AX203 WiFi)

---

## 1. Project Overview

AI OS is a custom Debian 13 (Trixie) based operating system designed to boot directly into an AI-first interface. The system targets the Acer Nitro V15 laptop with dual SSD setup (Windows on Kingston 256GB, AI OS on WD 512GB).

### Core Philosophy
- **One ISO → Boot → Install → API Key → Ready**
- Voice-first interaction: wake word "Компьютер" (Computer)
- Local LLM by default (privacy), cloud LLM optional
- Self-developing: agent can write code, install packages, modify system

---

## 2. Architecture Summary

```
aios-build/
├── config/
│   ├── package-lists/       # Debian package lists (220 packages)
│   ├── hooks/               # Chroot hooks (9998-nvidia, 9999-aios-setup)
│   ├── includes.chroot/     # Rootfs overlay (systemd services, binaries, etc.)
│   ├── includes.binary/     # ISO boot files (GRUB theme)
│   ├── includes.installer/  # Preseed for automated install
│   ├── bootstrap            # live-build bootstrap config
│   └── common               # live-build common config (empty)
├── src/
│   ├── agent/aios_agent.py  # Core agent (799 lines)
│   ├── voice/voice_pipeline.py  # Voice pipeline (403 lines)
│   ├── gui/overlay.py       # Wayland GUI with eww (523 lines)
│   └── policy/policy.yaml   # Security policy (159 lines)
├── scripts/
│   ├── build.sh             # Docker + live-build (184 lines)
│   └── build-simple.sh      # Direct debootstrap (203 lines)
└── output/                  # Built ISO artifacts
```

---

## 3. Build System Analysis

### 3.1 Primary Build (`scripts/build.sh`)
- **Method:** Docker-based live-build (Debian trixie container)
- **Platform:** Forces `linux/amd64` for live-build compatibility
- **Privileges:** Requires `--privileged`, `--cap-add=ALL`, device access
- **Output:** Hybrid ISO (BIOS + UEFI), Secure Boot enabled
- **Duration:** 15-30 minutes
- **Key live-build options:**
  - `--distribution trixie`
  - `--binary-images iso-hybrid`
  - `--bootloader grub-efi`
  - `--chroot-filesystem squashfs`
  - `--uefi-secure-boot enable`
  - `--archive-areas 'main contrib non-free non-free-firmware'`

### 3.2 Alternative Build (`scripts/build-simple.sh`)
- **Method:** Direct debootstrap + chroot (no Docker)
- **Requirement:** Must run on Linux (not macOS)
- **Steps:** debootstrap → apt install → run hooks → overlay → squashfs → xorriso
- **Use case:** Linux build hosts, CI/CD, debugging

### 3.3 Build Dependencies
| Tool | Purpose |
|------|---------|
| `live-build` | Debian live system builder |
| `debootstrap` | Base system bootstrap |
| `squashfs-tools` | Compressed rootfs |
| `xorriso` | ISO creation |
| `grub-efi-amd64-signed` | UEFI bootloader |
| `shim-signed` | Secure Boot shim |
| `docker` | Build isolation (build.sh) |

---

## 4. Package Analysis (220 packages in `aios.list.chroot`)

### Categories
| Category | Count | Key Packages |
|----------|-------|--------------|
| **Kernel/Firmware** | 11 | linux-image-amd64, firmware-iwlwifi, intel-microcode |
| **Boot/Initramfs** | 8 | live-boot, grub-efi-amd64-signed, shim-signed |
| **System Core** | 13 | systemd, dbus, sudo, policykit-1 |
| **Network** | 9 | network-manager, wpasupplicant, firewalld |
| **Wayland/Graphics** | 15 | sway, waybar, eww, grim, slurp, swaylock |
| **X11 Compat** | 4 | xwayland, xserver-xorg-video-all |
| **NVIDIA** | 2 | nvidia-detect (driver via hook) |
| **Audio** | 8 | pipewire, wireplumber, pavucontrol |
| **Bluetooth** | 4 | bluez, blueman |
| **Fonts** | 8 | fonts-noto*, fonts-liberation2, fonts-roboto |
| **Terminal/CLI** | 22 | foot, zsh, fish, fzf, ripgrep, bat, eza, jq, yq, git, vim, neovim |
| **Python (Agent)** | 27 | python3, aiohttp, pydantic, numpy, scipy, opencv, dbus-next, evdev |
| **Build Tools** | 14 | build-essential, cmake, cargo, rustc, golang, nodejs |
| **LLM/AI Runtime** | 3 | ollama, llama-cpp-python |
| **Voice** | 4 | whisper.cpp, piper-tts, porcupine |
| **VLM** | 3 | python3-torch, python3-torchvision, llava |
| **System Tools** | 14 | udev, smartmontools, nvme-cli, tlp, powertop |
| **Security** | 6 | apparmor, auditd, fail2ban, ufw |
| **Filesystem** | 7 | btrfs-progs, cryptsetup, lvm2 |
| **Monitoring** | 6 | prometheus-node-exporter, htop, iotop, nethogs |

### Notable Omissions / Risks
- **`eww`** — Not in Debian repos; must be built from source or added via third-party repo
- **`whisper.cpp`** — Not in Debian repos; binary download required
- **`piper-tts`** — Not in Debian repos
- **`porcupine`** — Proprietary (Picovoice); requires license key
- **`llava`** — Not in Debian repos; Python package only
- **`llama-cpp-python`** — Python package; needs compilation (CMAKE)

**Recommendation:** Add custom APT repository or build these from source in hooks.

---

## 5. Core Components Deep Dive

### 5.1 AI Agent (`src/agent/aios_agent.py` — 799 lines)

**Architecture:**
- Async Python 3.11+ with `asyncio`, `aiohttp`, `aiosqlite`
- Plugin-based tool system (7 built-in tools)
- SQLite + sqlite-vec for persistent memory
- Policy engine integration (allow/deny/ask per tool)
- Ollama local LLM client + cloud fallback

**Tools Implemented:**
| Tool | Danger Level | Confirmation | Description |
|------|--------------|--------------|-------------|
| `terminal` | 1 | Ask | Shell command execution |
| `file` | 1 | Ask (write/delete) | File read/write/list/delete |
| `package` | 2 | Yes | apt install/remove/update |
| `systemd` | 1 | Ask | Service management |
| `input` | 2 | Yes | Mouse/keyboard simulation (ydotool) |
| `screenshot` | 0 | Allow (capture) | grim + VLM analysis placeholder |
| `web_search` | 0 | Allow | Placeholder |

**Memory System:**
- `conversations` table: session-scoped message history with embeddings
- `facts` table: persistent key-value with confidence scores
- `tasks` table: task tracking
- Vector dimension: 768 (for sqlite-vec)

**Security Features:**
- Path allowlist: `/home/aios`, `/opt/aios`, `/var/lib/aios`, `/tmp`
- Policy engine with pattern matching
- Resource limits (timeout, memory, CPU)
- Dangerous command detection (rm -rf, dd, mkfs, etc.)

**Entry Points:**
- `--daemon` — Background service mode
- `--query "text"` — Single query mode
- Interactive REPL (default)

### 5.2 Voice Pipeline (`src/voice/voice_pipeline.py` — 403 lines)

**Pipeline:** Wake Word → STT → Agent → TTS

**Components:**
| Component | Technology | Model | Language |
|-----------|------------|-------|----------|
| Wake Word | Porcupine (Picovoice) / VAD fallback | Custom "компьютер" | Russian |
| STT | whisper.cpp | ggml-base.bin | Russian |
| TTS | Piper | ru_RU-irina-medium.onnx | Russian |

**Audio Stack:**
- Capture: `sounddevice` (PortAudio) → 16kHz mono, 100ms chunks
- Playback: `aplay` (ALSA) via PipeWire
- VAD: Energy-based silence detection

**Configuration (`VoiceConfig`):**
- `wake_word_sensitivity: 0.5`
- `vad_threshold: 0.5`
- `sample_rate: 16000`
- `stt_threads: 4`

**Model Paths:**
- `/var/lib/aios/models/porcupine_computer_ru.ppn`
- `/var/lib/aios/models/ggml-base.bin`
- `/var/lib/aios/models/ru_RU-irina-medium.onnx`

**Integration Points:**
- Callbacks: `on_wake`, `on_transcript`, `on_response`
- Daemon mode with systemd service
- Requires `audio` group for microphone access

### 5.3 GUI Overlay (`src/gui/overlay.py` — 523 lines)

**Stack:**
- Compositor: **Sway** (Wayland)
- Bar: **Waybar** (minimal status)
- Overlay: **Eww** (Rust, declarative Yuck/SCSS)
- Terminal: **foot**

**Windows:**
1. **Indicator** (40×40, top-right) — State icon: idle/listening/thinking/speaking
2. **Overlay** (800×600, center) — Full chat UI with message history, input, tool output

**Keybindings (Sway):**
| Key | Action |
|-----|--------|
| `Super+Return` | Terminal (foot) |
| `Super+D` | App launcher (wofi) |
| `Super+E` | Open AI overlay |
| `Super+Shift+E` | Close overlay |
| `Super+Shift+L` | Lock (swaylock) |

**Eww Variables (Python → Eww via `eww update`):**
- `aios_status` — Status text
- `aios_state` — idle/listening/thinking/speaking
- `aios_messages` — JSON array of `{role, content}`
- `aios_tool_output` — Current tool output
- `aios_show_tools` — Boolean
- `aios_indicator_icon` — Emoji for indicator

**Generated Configs:**
- `/opt/aios/gui/eww/eww.yuck` — Widget definitions
- `/opt/aios/gui/eww/eww.scss` — Styling (Catppuccin Mocha theme)
- `/opt/aios/gui/eww/eww.toml` — Window config
- `/opt/aios/gui/waybar/config` + `style.css`
- `/etc/sway/config` + `~/.config/sway/config`

### 5.4 Security Policy (`src/policy/policy.yaml` — 159 lines)

**Default Action:** `ask` (require confirmation)

**Rule Structure:**
```yaml
- tool: "terminal"
  pattern: "*"
  action: "ask"
  reason: "Command execution can modify system state"
  exceptions:
    - pattern: "^(ls|cat|grep|...)"
      action: "allow"
```

**Tool Policies:**
| Tool | Read-only | Write/Dangerous | Exceptions |
|------|-----------|-----------------|------------|
| terminal | ls, cat, grep, find, ps, df | All others | Read-only commands allowed |
| file | read, list, stat | write, append, delete, mkdir | `/tmp`, `/home/aios`, `/opt/aios`, `/var/lib/aios` allowed |
| package | search, list | update, install, remove | Common dev packages allowed |
| systemd | status, logs | start, stop, restart, enable, disable | aios-* services allowed |
| input | — | All | type ≤100 chars allowed |
| screenshot | capture | analyze | — |
| web_search | All | — | — |

**Resource Limits:**
- `max_command_timeout: 300s`
- `max_file_size_mb: 100`
- `max_concurrent_tools: 3`
- `max_memory_mb: 2048`
- `max_cpu_percent: 80`

**Filesystem Access:**
- **Read-only:** `/etc`, `/usr`, `/boot`, `/sys`, `/proc`
- **Read-write:** `/home/aios`, `/opt/aios`, `/var/lib/aios`, `/tmp`
- **Denied:** `/root`, `/etc/shadow`, `/etc/sudoers`, `/etc/ssh/sshd_config`

**Network:**
- Local: allowed
- Internet: allowed
- Domain filtering: configurable

**Schedule:**
- Background tasks only on AC power
- Optional quiet hours (23:00–07:00)

---

## 6. System Integration (systemd Services)

### 6.1 Services Defined
| Service | Description | Dependencies | Resources |
|---------|-------------|--------------|-----------|
| `ollama.service` | LLM inference server | — | — |
| `aios-agent.service` | Core AI agent | ollama, network-online | 2GB RAM, 80% CPU |
| `aios-voice.service` | Voice pipeline | sound.target, aios-agent | 1GB RAM, 50% CPU |
| `aios-gui.service` | GUI overlay | graphical-session, wayland, aios-agent/voice | 512MB RAM, 30% CPU |
| `aios-first-boot.service` | First boot setup | — | — |

### 6.2 Security Hardening (all services)
```ini
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/opt/aios /var/lib/aios /home/aios /tmp
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictRealtime=true
RestrictSUIDSGID=true
RemoveIPC=true
```

### 6.3 User & Permissions
- **User:** `aios` (UID 1000)
- **Groups:** sudo, audio, video, plugdev, netdev, bluetooth, render, disk, input
- **Password:** `aios` (both user and root)
- **Sudo:** Passwordless via `/etc/sudoers.d/aios`
- **Auto-login:** tty1 via getty override

---

## 7. First Boot Flow (`first-boot.sh`)

1. **Check marker** — Skip if `/var/lib/aios/.first_boot_done` exists
2. **Welcome banner** — ASCII art
3. **Cloud API Key** — Optional, validates OpenAI/Anthropic format
4. **Preferences:**
   - Language (default: ru)
   - Wake word (default: компьютер)
   - Local model (default: qwen2.5:7b-instruct-q4_K_M)
5. **Write `/etc/aios/user.conf`** (600, owned by aios)
6. **Download LLM model** — `ollama pull` via temporary service start
7. **Voice models** — Placeholder (should be pre-bundled)
8. **Enable services** — ollama, aios-agent, aios-voice, aios-gui
9. **SSH key** — Ed25519 for aios user
10. **Mark complete** — Touch `.first_boot_done`, reboot

---

## 8. NVIDIA Driver Hook (`9998-nvidia.chroot`)

**Detection:** `lspci | grep -qi nvidia`  
**Driver Selection:** `nvidia-detect` → extracts version (default: 550)  
**Packages:** `nvidia-driver-${VER}`, `nvidia-settings`, `nvidia-smi`, `libcuda1`, `nvidia-cuda-toolkit`, `clinfo`  
**Config:**
- `/etc/modprobe.d/nvidia.conf` — MSI, PowerMizer, DRM modeset
- `/etc/X11/xorg.conf.d/10-nvidia.conf` — Primary GPU, AllowEmptyInitialConfiguration
- `/etc/environment.d/nvidia.conf` — GBM_BACKEND=nvidia-drm, WLR_RENDERER=vulkan
- `nvidia-persistenced` enabled
- Modules: nvidia, nvidia_drm, nvidia_uvm

---

## 9. Setup Hook (`9999-aios-setup.chroot`)

**Key Actions:**
1. Create `aios` user with groups
2. Passwordless sudo
3. Auto-login on tty1
4. **Disable sleep/hibernate completely** (systemd-sleep.conf)
5. **Ignore lid switch** (logind.conf.d)
6. NetworkManager config (internal DHCP, systemd-resolved)
7. systemd-resolved (1.1.1.1, 8.8.8.8, DoT)
8. UFW: deny incoming, allow outgoing, allow RFC1918
9. AppArmor enforce
10. TLP: charge thresholds (75/80%), restore on battery
11. Enable services: NetworkManager, bluetooth, resolved, timesyncd, fstrim, ufw, fail2ban
12. Create directories: `/opt/aios`, `/var/lib/aios`, `/etc/aios`
13. MOTD with ASCII banner

---

## 10. Installer Preseed (`preseed.cfg`)

- **Locale:** en_US, ru_RU.UTF-8, US keyboard with Alt+Shift toggle
- **Network:** DHCP, hostname `aios`
- **User:** `aios` / `aios`, no root login
- **Timezone:** Europe/Moscow, NTP (time.google.com)
- **Partitioning:** Manual (reference only — **must preserve Windows**)
- **Bootloader:** GRUB EFI on `/dev/nvme0n1`
- **Post-install:** Enable services, create aios user, sudoers

---

## 11. GRUB Configuration

- **Timeout:** 10s
- **Theme:** 1920×1080, gfxterm, custom background support
- **Entries:**
  - AI OS Live (default)
  - AI OS Live (Failsafe)
  - AI OS Install (Graphical)
  - AI OS Install (Text)
  - Memory Test
  - Advanced: Debug, No Splash
- **Kernel params:** `nouveau.modeset=0 i915.enable_psr=0`

---

## 12. Identified Issues & Risks

### 12.1 Critical (Blockers)
| Issue | Impact | Fix |
|-------|--------|-----|
| **Missing packages in Debian repos** | Build fails or incomplete ISO | Add custom repo or build from source in hooks: `eww`, `whisper.cpp`, `piper-tts`, `porcupine`, `llava`, `llama-cpp-python` |
| **Porcupine license** | Wake word won't work without key | Bundle `.ppn` file, require `PORCUPINE_ACCESS_KEY` env, or implement VAD-only fallback |
| **macOS build host** | `build-simple.sh` requires Linux | Use `build.sh` (Docker) on macOS; document clearly |

### 12.2 High Priority
| Issue | Impact | Fix |
|-------|--------|-----|
| **Voice models not bundled** | First boot downloads fail offline | Pre-download `ggml-base.bin` and `ru_RU-irina-medium.onnx` into ISO |
| **Eww not in Debian** | GUI won't start | Add `cargo install eww` in hook or use COPR/third-party repo |
| **Ollama service** | Not in package list | Add `ollama` to package list or install via script in hook |
| **Python dependencies** | `pydantic`, `aiosqlite`, `sqlite-vec` not in apt | Use `pip install --break-system-packages` in hook or vendor |

### 12.3 Medium Priority
| Issue | Impact | Fix |
|-------|--------|-----|
| **NVIDIA hook runs in chroot** | `lspci` won't detect host GPU | Move driver install to first-boot or live-boot hook |
| **Secure Boot + NVIDIA** | Unsigned kernel modules fail | Sign kernel modules or disable Secure Boot for NVIDIA |
| **Wayland + NVIDIA** | GBM/DRM config fragile | Test on target hardware; add fallback to X11 |
| **Audio in systemd service** | `PULSE_RUNTIME_PATH` hardcoded to UID 1000 | Use `%U` or dynamic detection |
| **sqlite-vec** | Not packaged for Debian | Compile from source or use Python wheel |

### 12.4 Low Priority / Enhancements
- Add health checks to systemd services (`HealthCheck=...`)
- Implement VLM analysis in `ScreenshotTool`
- Add `web_search` implementation (SearXNG, Brave API, etc.)
- Encrypted memory at rest (SQLCipher)
- OTA update mechanism (`aios-update`)
- Plugin marketplace for tools

---

## 13. Build Verification Checklist

### Pre-build
- [ ] Docker installed and running (for `build.sh`)
- [ ] Linux host with debootstrap, squashfs-tools, xorriso, grub-efi (for `build-simple.sh`)
- [ ] Network access to deb.debian.org
- [ ] Sufficient disk space (~15GB for build, ~4GB ISO)

### Post-build
- [ ] ISO boots in VM (QEMU/KVM)
- [ ] Live environment starts Sway + Waybar
- [ ] Eww indicator appears top-right
- [ ] `Super+E` opens overlay
- [ ] `Super+Return` opens foot terminal
- [ ] Audio works (PipeWire + PipeWire-Pulse)
- [ ] NetworkManager connects WiFi
- [ ] NVIDIA driver loads (`nvidia-smi`)
- [ ] Ollama serves models (`ollama list`)
- [ ] Agent responds to query (`aios-agent --query "test"`)
- [ ] Voice pipeline starts (`aios-voice --test-tts "test"`)
- [ ] Installer works (manual partitioning)
- [ ] First boot completes on target hardware

---

## 14. File Inventory

### Source Code (editable)
```
/Users/aleksei/Documents/aios-build/
├── README.md                                    (225 lines)
├── scripts/
│   ├── build.sh                                 (184 lines)
│   └── build-simple.sh                          (203 lines)
├── src/
│   ├── agent/aios_agent.py                      (799 lines)
│   ├── voice/voice_pipeline.py                  (403 lines)
│   ├── gui/overlay.py                           (523 lines)
│   └── policy/policy.yaml                       (159 lines)
├── config/
│   ├── package-lists/aios.list.chroot           (220 lines)
│   ├── hooks/9999-aios-setup.chroot             (135 lines)
│   ├── hooks/9998-nvidia.chroot                 (71 lines)
│   ├── bootstrap                                (52 lines)
│   ├── common                                   (6 lines)
│   ├── includes.binary/boot/grub/grub.cfg       (57 lines)
│   ├── includes.installer/preseed.cfg           (81 lines)
│   └── includes.chroot/
│       ├── etc/systemd/system/
│       │   ├── aios-agent.service               (45 lines)
│       │   ├── aios-voice.service               (50 lines)
│       │   ├── aios-gui.service                 (51 lines)
│       │   ├── aios-first-boot.service          (not read)
│       │   └── ollama.service                   (not read)
│       └── opt/aios/bin/
│           ├── aios-agent                       (23 lines)
│           ├── aios-voice                       (26 lines)
│           ├── aios-gui                         (47 lines)
│           └── first-boot.sh                    (211 lines)
```

### Build Artifacts (generated)
```
/Users/aleksei/Documents/aios-build/
├── build/              # Docker live-build workspace
├── build-simple/       # Direct debootstrap workspace
│   ├── rootfs/         # Chroot filesystem
│   ├── boot/           # Kernel/initrd
│   └── iso/            # ISO staging
└── output/             # Final ISOs + checksums
```

---

## 15. Recommendations

### Immediate (Before Next Build)
1. **Add missing packages to hooks** — Create `9997-ai-packages.chroot` to install `eww`, `whisper.cpp`, `piper`, `ollama` from source
2. **Bundle voice models** — Download `ggml-base.bin` and `ru_RU-irina-medium.onnx` into `config/includes.chroot/var/lib/aios/models/`
3. **Fix NVIDIA hook** — Move to `9999-aios-setup.chroot` or first-boot; `lspci` doesn't work in chroot
4. **Add Python deps** — `pip install aiosqlite pydantic pydantic-settings sqlite-vec` in setup hook
5. **Test on target hardware** — Acer Nitro V15 with RTX 3050

### Short-term
1. **CI/CD pipeline** — GitHub Actions with `build.sh` on Ubuntu runners
2. **Automated testing** — QEMU boot test + basic smoke tests
3. **Version tracking** — Embed git commit in ISO (`/etc/aios/version`)
4. **Documentation** — Expand README with troubleshooting, customization

### Long-term
1. **Encrypted memory** — SQLCipher or fscrypt on `/var/lib/aios`
2. **Plugin system** — Dynamic tool loading from `/opt/aios/plugins`
3. **Mobile companion** — React Native app for remote control
4. **Multi-user** — Per-user agent instances with isolated memory

---

## 16. Quick Reference Commands

```bash
# Build ISO (macOS/Linux with Docker)
cd /Users/aleksei/Documents/aios-build
./scripts/build.sh

# Build ISO (Linux native)
./scripts/build-simple.sh

# Write to USB
sudo dd if=output/aios-*.iso of=/dev/sdX bs=4M status=progress conv=fsync

# Test in QEMU
qemu-system-x86_64 -enable-kvm -m 4G -cdrom output/aios-*.iso

# Run agent locally
python3 -m src.agent.aios_agent --query "Hello"

# Test voice TTS
python3 -m src.voice.voice_pipeline --test-tts "Привет"

# Generate GUI config
python3 -m src.gui.overlay

# Check build output
ls -lh output/
cat output/aios-*.sha256
```

---

**Report End**  
*Generated for audit purposes. Review before production deployment.*