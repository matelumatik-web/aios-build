#!/usr/bin/env python3
"""
AI OS GUI Overlay
Wayland-native overlay bar using eww (Rust) + Python backend
"""
import asyncio
import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────
@dataclass
class GUIConfig:
    # Wayland
    compositor: str = "sway"
    bar: str = "eww"  # eww, waybar, or custom

    # Overlay
    overlay_width: int = 800
    overlay_height: int = 600
    position: str = "center"  # center, top, bottom

    # Theme
    theme: str = "dark"
    accent_color: str = "#00d4aa"
    bg_color: str = "#1e1e2e"
    fg_color: str = "#cdd6f4"

    # Paths
    eww_config: Path = Path("/opt/aios/gui/eww")
    assets_dir: Path = Path("/opt/aios/gui/assets")


CONFIG = GUIConfig()
logger = logging.getLogger("aios.gui")

# ──────────────────────────────────────────────
# EWW Widget Definitions (generated)
# ──────────────────────────────────────────────
EWW_YUCK = r'''
(defwindow overlay
  :geometry "800x600"
  :anchor "center"
  :layer "overlay"
  :exclusivity "none"
  :keymode "on-demand"
  (box :orientation "v" :space-evenly false :class "overlay-container"
    ;; Header
    (box :orientation "h" :class "header" :space-evenly false
      (label :class "title" :text "AI OS")
      (label :class "status" :text (aios_status))
      (button :class "close-btn" :onclick "(aios_hide)" "✕")
    )

    ;; Conversation area
    (scroll :class "conversation"
      (box :orientation "v" :space-evenly false :class "messages"
        (foreach msg (aios_messages)
          (box :orientation "v" :class "message" :space-evenly false
            (label :class (concat "role-" (msg.role)) :text (msg.role))
            (label :class "content" :text (msg.content))
          )
        )
      )
    )

    ;; Input area
    (box :orientation "h" :class "input-area" :space-evenly false
      (button :class "mic-btn" :onclick "(aios_listen)" :text "🎤")
      (entry :class "text-input"
        :onchange "(aios_input_changed $value)"
        :onaccept "(aios_send)"
        :placeholder "Спроси что угодно..."
      )
      (button :class "send-btn" :onclick "(aios_send)" :text "→")
    )

    ;; Tool output / status
    (reveal :reveal (aios_show_tools)
      (box :orientation "v" :class "tool-output"
        (label :class "tool-title" :text "Выполняю...")
        (label :class "tool-content" :text (aios_tool_output))
      )
    )
  )
)

(defwindow indicator
  :geometry "40x40"
  :anchor "top-right"
  :layer "overlay"
  :exclusivity "none"
  (button :class (concat "indicator-" (aios_state)) :onclick "(aios_toggle)"
    (label :text (aios_indicator_icon))
  )
)
'''

EWW_SCSS = r'''
$accent: #00d4aa;
$bg: #1e1e2e;
$fg: #cdd6f4;
$muted: #6c7086;
$card: #282838;
$border: #313244;

* {
  font-family: "JetBrains Mono", "Fira Code", monospace;
  font-size: 14px;
  color: $fg;
}

.overlay-container {
  background: $bg;
  border: 2px solid $accent;
  border-radius: 16px;
  padding: 20px;
  min-width: 800px;
  min-height: 600px;
}

.header {
  margin-bottom: 16px;
}

.title {
  font-size: 24px;
  font-weight: bold;
  color: $accent;
}

.status {
  margin-left: 16px;
  color: $muted;
}

.close-btn {
  margin-left: auto;
  background: transparent;
  border: none;
  color: $muted;
  font-size: 20px;
  padding: 4px 8px;
}
.close-btn:hover { color: $fg; }

.conversation {
  max-height: 400px;
  margin-bottom: 16px;
}

.message {
  margin-bottom: 12px;
  padding: 12px;
  background: $card;
  border-radius: 8px;
}

.role-user { color: $accent; font-weight: bold; }
.role-assistant { color: #f9e2af; font-weight: bold; }
.role-tool { color: $muted; font-size: 12px; }

.content { margin-top: 4px; }

.input-area {
  border-top: 1px solid $border;
  padding-top: 16px;
}

.mic-btn {
  background: $accent;
  color: $bg;
  border: none;
  border-radius: 8px;
  padding: 8px 16px;
  margin-right: 12px;
}
.mic-btn:hover { background: lighten($accent, 10%); }
.mic-btn:active { background: darken($accent, 10%); }
.mic-btn.listening { background: #f38ba8; animation: pulse 1s infinite; }

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.6; }
}

.text-input {
  flex-grow: 1;
  background: $card;
  border: 1px solid $border;
  border-radius: 8px;
  padding: 10px 16px;
  margin-right: 12px;
}
.text-input:focus { border-color: $accent; }

.send-btn {
  background: $accent;
  color: $bg;
  border: none;
  border-radius: 8px;
  padding: 8px 20px;
  font-weight: bold;
}

.tool-output {
  margin-top: 16px;
  padding: 12px;
  background: $card;
  border-radius: 8px;
  border-left: 3px solid $accent;
}

.tool-title { font-weight: bold; color: $accent; margin-bottom: 8px; }
.tool-content { font-family: monospace; font-size: 12px; color: $muted; }

/* Indicator */
.indicator-idle { background: $bg; border: 2px solid $border; border-radius: 50%; }
.indicator-listening { background: $accent; border: 2px solid $accent; border-radius: 50%; animation: pulse 1s infinite; }
.indicator-thinking { background: #f9e2af; border: 2px solid #f9e2af; border-radius: 50%; }
.indicator-speaking { background: #fab387; border: 2px solid #fab387; border-radius: 50%; }

.indicator-idle label { color: $muted; }
.indicator-listening label { color: $bg; }
.indicator-thinking label { color: #1e1e2e; }
.indicator-speaking label { color: #1e1e2e; }
'''

# ──────────────────────────────────────────────
# GUI Backend (Python - communicates with eww via JSON)
# ──────────────────────────────────────────────
class GUIBackend:
    def __init__(self, config: GUIConfig = CONFIG):
        self.config = config
        self.state = "idle"  # idle, listening, thinking, speaking
        self.messages: List[Dict[str, str]] = []
        self.tool_output = ""
        self.show_tools = False
        self.input_text = ""
        self.callbacks: Dict[str, callable] = {}

    def set_callback(self, name: str, fn: callable):
        self.callbacks[name] = fn

    def add_message(self, role: str, content: str):
        self.messages.append({"role": role, "content": content})
        self._update_eww("messages", self.messages)

    def set_status(self, status: str):
        self._update_eww("status", status)

    def set_state(self, state: str):
        self.state = state
        self._update_eww("state", state)

    def set_tool_output(self, output: str, show: bool = True):
        self.tool_output = output
        self.show_tools = show
        self._update_eww("tool_output", output)
        self._update_eww("show_tools", show)

    def set_input(self, text: str):
        self.input_text = text

    def _update_eww(self, var: str, value: Any):
        """Update eww variable via eww update"""
        try:
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, str):
                value = f'"{value}"'
            subprocess.run(["eww", "update", f"aios_{var}={value}"], check=False, capture_output=True)
        except Exception as e:
            logger.debug(f"eww update failed: {e}")

    # ──────────────────────────────────────────────
    # EWW Callback Handlers
    # ──────────────────────────────────────────────
    async def on_toggle(self):
        if self.state == "idle":
            await self.on_listen()
        else:
            await self.on_hide()

    async def on_listen(self):
        self.set_state("listening")
        if "on_listen" in self.callbacks:
            await self.callbacks["on_listen"]()

    async def on_send(self):
        text = self.input_text.strip()
        if not text:
            return
        self.add_message("user", text)
        self.input_text = ""
        self.set_state("thinking")
        if "on_query" in self.callbacks:
            await self.callbacks["on_query"](text)

    async def on_hide(self):
        self.set_state("idle")
        if "on_hide" in self.callbacks:
            await self.callbacks["on_hide"]()

    async def on_input_changed(self, text: str):
        self.input_text = text


# ──────────────────────────────────────────────
# EWW Config Generator
# ──────────────────────────────────────────────
def generate_eww_config(config: GUIConfig = CONFIG):
    """Generate eww configuration files"""
    config.eww_config.mkdir(parents=True, exist_ok=True)
    config.assets_dir.mkdir(parents=True, exist_ok=True)

    # eww.yuck
    (config.eww_config / "eww.yuck").write_text(EWW_YUCK)

    # eww.scss
    (config.eww_config / "eww.scss").write_text(EWW_SCSS)

    # eww.toml
    (config.eww_config / "eww.toml").write_text(f'''
[window.overlay]
geometry = "{config.overlay_width}x{config.overlay_height}"
anchor = "{config.position}"
layer = "overlay"
exclusivity = "none"
keymode = "on-demand"

[window.indicator]
geometry = "40x40"
anchor = "top-right"
layer = "overlay"
exclusivity = "none"

[variables]
aios_status = "Готов"
aios_state = "idle"
aios_messages = []
aios_tool_output = ""
aios_show_tools = false
aios_indicator_icon = "🤖"
''')

    logger.info(f"Generated eww config at {config.eww_config}")


# ──────────────────────────────────────────────
# Sway Config
# ──────────────────────────────────────────────
SWAY_CONFIG = r'''
# AI OS Sway Configuration
# Place at ~/.config/sway/config or /etc/sway/config

# Variables
set $term foot
set $menu wofi --show drun
set $lock swaylock -f -c 1e1e2e
set $bg #1e1e2e

# Output
output * bg $bg solid_color
output * scale auto

# Input
input type:keyboard {
  xkb_layout us,ru
  xkb_options grp:alt_shift_toggle
}
input type:touchpad {
  tap enabled
  natural_scroll enabled
}

# Autostart
exec_always systemctl --user import-environment
exec_always dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP=sway
exec_always swayidle -w \
  timeout 300 'swaylock -f -c 1e1e2e' \
  timeout 600 'wlopm --off *' \
  resume 'wlopm --on *'
exec_always waybar -c /opt/aios/gui/waybar/config -s /opt/aios/gui/waybar/style.css
exec_always eww -c /opt/aios/gui/eww daemon
exec_always eww -c /opt/aios/gui/eww open indicator

# Keybindings
bindsym $mod+Return exec $term
bindsym $mod+Shift+q kill
bindsym $mod+d exec $menu
bindsym $mod+Shift+l exec $lock
bindsym $mod+e exec eww -c /opt/aios/gui/eww open overlay
bindsym $mod+Shift+e exec eww -c /opt/aios/gui/eww close overlay

# Media keys
bindsym XF86AudioRaiseVolume exec wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%+
bindsym XF86AudioLowerVolume exec wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-
bindsym XF86AudioMute exec wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle
bindsym XF86AudioMicMute exec wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle

# Gaps
gaps inner 8
gaps outer 4

# Layout
default_layout splith

# Floating
for_window [app_id="pavucontrol"] floating enable
for_window [app_id="blueman-manager"] floating enable
for_window [title="AI OS"] floating enable, border pixel 2 #00d4aa

# Rules
assign [app_id="foot"] 1
assign [app_id="firefox"] 2

# Bar
bar {
  position top
  workspace_buttons yes
  tray_output primary
  status_command waybar -c /opt/aios/gui/waybar/config
  font pango:JetBrains Mono 12
  colors {
    background #1e1e2e
    statusline #cdd6f4
    separator #313244
    focused_workspace  #00d4aa #00d4aa #1e1e2e
    active_workspace   #313244 #313244 #cdd6f4
    inactive_workspace #1e1e2e #1e1e2e #6c7086
    urgent_workspace   #f38ba8 #f38ba8 #1e1e2e
  }
}
'''

# ──────────────────────────────────────────────
# Waybar Config (minimal status bar)
# ──────────────────────────────────────────────
WAYBAR_CONFIG = r'''
{
  "layer": "top",
  "position": "top",
  "height": 32,
  "modules-left": ["sway/workspaces", "sway/mode"],
  "modules-center": ["clock"],
  "modules-right": ["pulseaudio", "network", "battery", "tray"],
  "sway/workspaces": {
    "disable-scroll": true,
    "all-outputs": true,
    "format": "{icon}",
    "format-icons": {
      "1": "1", "2": "2", "3": "3", "4": "4", "5": "5",
      "6": "6", "7": "7", "8": "8", "9": "9", "10": "10"
    }
  },
  "clock": { "format": "{:%H:%M}", "format-alt": "{:%Y-%m-%d %H:%M:%S}" },
  "pulseaudio": {
    "format": "{volume}% {icon}",
    "format-bluetooth": "{volume}% 🎧",
    "format-muted": "🔇",
    "format-icons": { "headphone": "🎧", "hands-free": "🎧", "headset": "🎧", "phone": "📱", "portable": "📱", "car": "🚗", "default": ["🔈", "🔉", "🔊"] }
  },
  "network": { "format-wifi": "{essid} {signalStrength}%", "format-ethernet": "🌐", "format-disconnected": "❌" },
  "battery": {
    "format": "{capacity}% {icon}",
    "format-charging": "{capacity}% ⚡",
    "format-full": "🔋",
    "format-icons": ["🔋", "🔋", "🔋", "🔋", "🔋"]
  },
  "tray": { "icon-size": 16, "spacing": 4 }
}
'''

WAYBAR_STYLE = r'''
* { font-family: "JetBrains Mono", monospace; font-size: 12px; }
window#waybar { background: #1e1e2e; border-bottom: 1px solid #313244; }
#workspaces button { padding: 0 8px; color: #6c7086; }
#workspaces button.focused { color: #00d4aa; background: #282838; border-radius: 4px; }
#clock { color: #cdd6f4; padding: 0 16px; }
#pulseaudio, #network, #battery { color: #cdd6f4; padding: 0 12px; }
#tray { padding: 0 8px; }
'''

# ──────────────────────────────────────────────
# Setup Function
# ──────────────────────────────────────────────
def setup_gui(config: GUIConfig = CONFIG):
    """Generate all GUI configuration files"""
    generate_eww_config(config)

    # Waybar
    waybar_dir = config.eww_config.parent / "waybar"
    waybar_dir.mkdir(parents=True, exist_ok=True)
    (waybar_dir / "config").write_text(WAYBAR_CONFIG)
    (waybar_dir / "style.css").write_text(WAYBAR_STYLE)

    # Sway config
    sway_dir = Path("/etc/sway")
    sway_dir.mkdir(parents=True, exist_ok=True)
    (sway_dir / "config").write_text(SWAY_CONFIG)

    # User config link
    user_sway = Path.home() / ".config/sway"
    user_sway.mkdir(parents=True, exist_ok=True)
    (user_sway / "config").write_text(SWAY_CONFIG)

    logger.info("GUI configuration generated")


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    setup_gui()
    print("GUI config generated")