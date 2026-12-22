# AI OS — Personal AI Station for Acer Nitro V15

> **One ISO → Boot → Install → API Key → Ready**

AI OS is a custom Debian-based operating system that boots directly into an AI-first interface. Speak "Компьютер" to activate, or use the overlay UI (Super+E).

---

## Hardware Target

| Component | Spec |
|-----------|------|
| **Laptop** | Acer Nitro V15 |
| **CPU** | Intel i5-13420H (8C/12T) |
| **RAM** | 16 GB DDR5 |
| **GPU** | NVIDIA RTX 3050 6 GB |
| **SSD 1** | Kingston 256 GB (Windows) |
| **SSD 2** | WD 512 GB (AI OS target) |
| **Wi-Fi** | Intel AX203 |

---

## Features

| Category | Implementation |
|----------|----------------|
| **Base OS** | Debian 13 (Trixie) minimal + live-build |
| **Local LLM** | Ollama + llama.cpp (qwen2.5:7b-instruct-q4_K_M) |
| **Cloud LLM** | OpenAI/Anthropic compatible (optional API key) |
| **Voice** | Wake word (Porcupine) → STT (whisper.cpp) → TTS (Piper) |
| **GUI** | Wayland (Sway) + Eww overlay + Waybar |
| **Memory** | SQLite + sqlite-vec (local, persistent) |
| **Tools** | Terminal, Files, Packages, Systemd, Input, Screenshots, VLM |
| **Security** | Policy engine (allow/deny/ask), AppArmor, sandboxed services |
| **Self-dev** | Background tasks only on AC power |
| **Power** | Sleep/hibernate disabled, lid close ignored |

---

## Quick Start

### 1. Build ISO (on any Linux/Docker)

```bash
cd aios-build
./scripts/build.sh
# Output: output/aios-YYYYMMDD-HHMM.iso
```

### 2. Write to USB

```bash
sudo dd if=output/aios-*.iso of=/dev/sdX bs=4M status=progress conv=fsync
```

### 3. Install on Acer Nitro V15

1. **Boot from USB** (F12 at boot)
2. **Choose "AI OS Install"** — **manual partitioning required:**
   - Keep Windows on Kingston 256GB
   - Install AI OS on WD 512GB (entire disk, ext4)
   - EFI partition: use existing or create 512MB
3. **First boot** → runs interactive setup:
   - Enter cloud API key (optional)
   - Choose wake word (default: "компьютер")
   - Downloads local model (~4 GB)
4. **Reboot** → login as `aios` / `aios`

### 4. Use AI OS

| Action | How |
|--------|-----|
| **Voice activate** | Say "Компьютер" |
| **Open overlay** | Press `Super+E` |
| **Terminal** | `Super+Enter` (foot) |
| **App launcher** | `Super+D` (wofi) |
| **Lock** | `Super+Shift+L` |

---

## Architecture

```
aios-build/
├── config/
│   ├── package-lists/     # Package lists for live-build
│   ├── hooks/             # Chroot hooks (setup, nvidia, etc.)
│   ├── includes.chroot/   # Files overlayed into rootfs
│   │   ├── etc/           # System config (systemd, network, etc.)
│   │   └── opt/aios/      # AI OS runtime
│   ├── includes.binary/   # ISO boot files (GRUB, theme)
│   └── includes.installer/# Installer preseed
├── src/
│   ├── agent/             # Core AI agent + tools
│   ├── voice/             # Voice pipeline (wake/STT/TTS)
│   ├── gui/               # Wayland overlay (Sway + Eww)
│   ├── memory/            # SQLite + vector memory
│   └── policy/            # Security policy engine
├── scripts/
│   └── build.sh           # Docker-based build script
└── output/                # Built ISO
```

---

## Key Components

### Agent (`src/agent/aios_agent.py`)
- Plugin-based tool system
- Conversation memory with SQLite + vectors
- LLM client (Ollama local + cloud fallback)
- Policy engine integration

### Voice (`src/voice/voice_pipeline.py`)
- Wake word: Porcupine ("компьютер") or VAD fallback
- STT: whisper.cpp (base model, Russian)
- TTS: Piper (ru_RU-irina-medium)
- Audio: PipeWire + sounddevice

### GUI (`src/gui/overlay.py`)
- Compositor: Sway (Wayland)
- Bar: Waybar (minimal status)
- Overlay: Eww (Rust-based, declarative UI)
- Indicator: Top-right corner (idle/listening/thinking/speaking)

### Policy (`src/policy/policy.yaml`)
- Tool-level allow/deny/ask
- Pattern matching on arguments
- Resource limits
- Filesystem access control

---

## Development

### Run Agent Locally
```bash
cd aios-build
python3 -m src.agent.aios_agent --query "What is 2+2?"
```

### Test Voice Pipeline
```bash
python3 -m src.voice.voice_pipeline --test-tts "Привет, это тест"
```

### Generate GUI Config
```bash
python3 -m src.gui.overlay
```

---

## Security Model

| Layer | Mechanism |
|-------|-----------|
| **Services** | systemd hardening (NoNewPrivileges, PrivateTmp, ProtectSystem=strict) |
| **Tools** | Policy engine (allow/deny/ask per tool + pattern) |
| **Filesystem** | Read-only /etc, /usr, /boot; RW only in /home/aios, /opt/aios, /var/lib/aios |
| **Network** | UFW default deny incoming, allow LAN |
| **AppArmor** | Enforcing mode |
| **Sudo** | Passwordless for aios (controlled via policy) |

---

## Customization

### Add Custom Tools
```python
# In agent startup
from src.agent.aios_agent import Tool, ToolResult

class MyTool(Tool):
    name = "mytool"
    description = "Does something cool"
    parameters = {"type": "object", "properties": {"arg": {"type": "string"}}}
    
    async def execute(self, args):
        return ToolResult(success=True, output=f"Did: {args['arg']}")

agent.register_tool(MyTool())
```

### Change Wake Word
Edit `/etc/aios/user.conf`:
```bash
AIOS_WAKE_WORD="джарвис"
```

### Add Cloud Model
```bash
AIOS_CLOUD_API_KEY="sk-..."
AIOS_CLOUD_MODEL="gpt-4o"
```

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| **No audio** | `pavucontrol` → check PipeWire, select correct device |
| **NVIDIA not working** | `nvidia-smi`, check `dmesg | grep -i nvidia`, ensure `nvidia-persistenced` running |
| **Wake word not detected** | Check microphone: `arecord -l`, adjust `vad_threshold` in config |
| **Overlay not showing** | `eww -c /opt/aios/gui/eww logs`, check Wayland: `echo $WAYLAND_DISPLAY` |
| **Model not loading** | `ollama list`, `ollama pull qwen2.5:7b-instruct-q4_K_M` |
| **Services not starting** | `systemctl status aios-agent aios-voice aios-gui ollama`, check `journalctl -u aios-agent` |

---

## License

MIT — Build your own AI station.

---

## Next Steps (v1.1+)

- [ ] Local VLM integration (llava/qwen2-vl for screen analysis)
- [ ] Plugin marketplace for tools
- [ ] Encrypted memory at rest
- [ ] OTA updates via `aios-update`
- [ ] Mobile companion app
- [ ] Multi-user support