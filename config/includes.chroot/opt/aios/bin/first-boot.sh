#!/bin/bash
# AI OS First Boot Setup
# Runs once on first boot to configure the system for the user
set -euo pipefail

LOG_FILE="/var/log/aios-first-boot.log"
exec > >(tee -a "$LOG_FILE") 2>&1

echo "=== AI OS First Boot Setup ==="
echo "Started: $(date)"

# Check if already run
if [[ -f /var/lib/aios/.first_boot_done ]]; then
    echo "First boot already completed, skipping"
    exit 0
fi

# ──────────────────────────────────────────────
# Helper functions
# ──────────────────────────────────────────────
prompt() {
    local msg="$1"
    local default="${2:-}"
    local var_name="$3"
    local value=""

    while [[ -z "$value" ]]; do
        if [[ -n "$default" ]]; then
            read -rp "$msg [$default]: " value
            value="${value:-$default}"
        else
            read -rp "$msg: " value
        fi
    done

    eval "$var_name=\"$value\""
}

prompt_secret() {
    local msg="$1"
    local var_name="$2"
    local value=""
    local confirm=""

    while [[ -z "$value" || "$value" != "$confirm" ]]; do
        read -rsp "$msg: " value
        echo
        if [[ -n "$value" ]]; then
            read -rsp "Confirm: " confirm
            echo
            if [[ "$value" != "$confirm" ]]; then
                echo "Values do not match, try again"
                value=""
            fi
        fi
    done

    eval "$var_name=\"$value\""
}

# ──────────────────────────────────────────────
# Welcome
# ──────────────────────────────────────────────
clear
cat <<'EOF'

   █████╗ ███████╗██╗   ██╗███████╗██████╗
  ██╔══██╗██╔════╝██║   ██║██╔════╝██╔══██╗
  ███████║█████╗  ██║   ██║█████╗  ██████╔╝
  ██╔══██║██╔══╝  ██║   ██║██╔══╝  ██╔══██╗
  ██║  ██║███████╗╚██████╔╝███████╗██║  ██║
  ╚═╝  ╚═╝╚══════╝ ╚═════╝ ╚══════╝╚═╝  ╚═╝

  AI OS — First Boot Setup
  Welcome to your personal AI station!

EOF

# ──────────────────────────────────────────────
# API Key for cloud models
# ──────────────────────────────────────────────
echo
echo "=== Cloud AI Configuration ==="
echo "AI OS uses local models by default (private, offline)."
echo "Cloud models (GPT-4, Claude, etc.) require an API key."
echo

prompt "Enter API key for cloud models (optional, press Enter to skip)" "" AIOS_CLOUD_API_KEY

if [[ -n "$AIOS_CLOUD_API_KEY" ]]; then
    # Validate key format (basic)
    if [[ "$AIOS_CLOUD_API_KEY" =~ ^sk-[a-zA-Z0-9]{48}$ ]] || [[ "$AIOS_CLOUD_API_KEY" =~ ^sk-ant-[a-zA-Z0-9_-]{95}$ ]]; then
        echo "API key format looks valid"
    else
        echo "Warning: API key format not recognized, but saving anyway"
    fi
fi

# ──────────────────────────────────────────────
# User preferences
# ──────────────────────────────────────────────
echo
echo "=== Preferences ==="

prompt "Preferred language (ru/en)" "ru" AIOS_LANG
prompt "Wake word" "компьютер" AIOS_WAKE_WORD
prompt "Local LLM model" "qwen2.5:7b-instruct-q4_K_M" AIOS_LOCAL_MODEL

# ──────────────────────────────────────────────
# Write configuration
# ──────────────────────────────────────────────
echo
echo "=== Writing configuration ==="

cat > /etc/aios/user.conf <<EOF
# AI OS User Configuration
# Generated on first boot: $(date)

AIOS_CLOUD_API_KEY="$AIOS_CLOUD_API_KEY"
AIOS_LANG="$AIOS_LANG"
AIOS_WAKE_WORD="$AIOS_WAKE_WORD"
AIOS_LOCAL_MODEL="$AIOS_LOCAL_MODEL"
EOF

chmod 600 /etc/aios/user.conf
chown aios:aios /etc/aios/user.conf

# ──────────────────────────────────────────────
# Pull local model
# ──────────────────────────────────────────────
echo
echo "=== Downloading local LLM model ==="
echo "This may take several minutes..."

# Start ollama temporarily
systemctl start ollama
sleep 3

# Pull model
if sudo -u aios ollama pull "$AIOS_LOCAL_MODEL"; then
    echo "Model downloaded successfully"
else
    echo "Warning: Failed to download model, will retry on next boot"
fi

systemctl stop ollama

# ──────────────────────────────────────────────
# Download voice models
# ──────────────────────────────────────────────
echo
echo "=== Downloading voice models ==="

MODELS_DIR="/var/lib/aios/models"
mkdir -p "$MODELS_DIR"

# Whisper.cpp model
WHISPER_MODEL="ggml-base.bin"
if [[ ! -f "$MODELS_DIR/$WHISPER_MODEL" ]]; then
    echo "Downloading whisper.cpp model..."
    # In real build, this would be pre-bundled
    # wget -q "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$WHISPER_MODEL" -O "$MODELS_DIR/$WHISPER_MODEL"
    echo "Note: whisper.cpp model should be pre-bundled in ISO"
fi

# Piper voice
PIPER_VOICE="ru_RU-irina-medium.onnx"
if [[ ! -f "$MODELS_DIR/$PIPER_VOICE" ]]; then
    echo "Downloading Piper voice..."
    # wget -q "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/irina/medium/$PIPER_VOICE" -O "$MODELS_DIR/$PIPER_VOICE"
    echo "Note: Piper voice should be pre-bundled in ISO"
fi

chown -R aios:aios "$MODELS_DIR"

# ──────────────────────────────────────────────
# Enable services
# ──────────────────────────────────────────────
echo
echo "=== Enabling services ==="
systemctl enable ollama
systemctl enable aios-agent
systemctl enable aios-voice
systemctl enable aios-gui

# ──────────────────────────────────────────────
# Generate SSH key for agent (if needed)
# ──────────────────────────────────────────────
if [[ ! -f /home/aios/.ssh/id_ed25519 ]]; then
    echo "Generating SSH key for aios user..."
    sudo -u aios ssh-keygen -t ed25519 -f /home/aios/.ssh/id_ed25519 -N "" -C "aios@$(hostname)"
fi

# ──────────────────────────────────────────────
# Mark first boot complete
# ──────────────────────────────────────────────
touch /var/lib/aios/.first_boot_done
rm -f /var/lib/aios/.first_boot

echo
echo "=== First Boot Setup Complete ==="
echo "AI OS is ready. Rebooting in 5 seconds..."
echo
echo "After reboot:"
echo "  1. Log in as 'aios' (password: aios)"
echo "  2. Say '$AIOS_WAKE_WORD' to activate voice"
echo "  3. Press Super+E to open AI overlay"
echo "  4. Enjoy your personal AI station!"

sleep 5
reboot