#!/usr/bin/env bash
# LinuxThermals installer: run once after cloning / after an update.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# The path ends up in .desktop Exec= lines; refuse shell metacharacters.
case "$SCRIPT_DIR" in
    *'`'*|*'$'*|*'"'*|*'\'*|*"'"*)
        echo "ERROR: path contains unsafe characters: $SCRIPT_DIR" >&2
        exit 1 ;;
esac

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SCRIPT_DIR/linuxthermals/__init__.py")"
echo "=== LinuxThermals $VERSION ==="

LT_BIN="$HOME/.local/bin/linuxthermals"
APP_DESKTOP="$HOME/.local/share/applications/linuxthermals.desktop"
AUTOSTART="$HOME/.config/autostart/linuxthermals.desktop"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

echo "==> Stopping any running instance..."
pkill -x linuxthermals 2>/dev/null && sleep 0.5 || true

echo "==> System packages..."
APT_PKGS=(python3-pip python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-xapp-1.0)
if command -v dpkg-query &>/dev/null; then
    missing=()
    for p in "${APT_PKGS[@]}"; do
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" || missing+=("$p")
    done
    if ((${#missing[@]})); then
        sudo apt install -y "${missing[@]}"
    else
        echo "  all present"
    fi
elif command -v dnf &>/dev/null; then
    sudo dnf install -y python3-pip python3-gobject python3-cairo gtk3 xapps
elif command -v pacman &>/dev/null; then
    sudo pacman -S --needed --noconfirm python-pip python-gobject python-cairo gtk3 xapp
else
    echo "WARNING: unknown package manager; install PyGObject, pycairo, GTK 3 and XApp."
fi

echo "==> Installing Python package..."
pip install --user --break-system-packages -q "$SCRIPT_DIR"
echo "  → $LT_BIN"

echo "==> Icon..."
mkdir -p "$ICON_DIR"
cp "$SCRIPT_DIR/linuxthermals/data/linuxthermals.svg" "$ICON_DIR/linuxthermals.svg"
gtk-update-icon-cache "$HOME/.local/share/icons/hicolor" --ignore-theme-index -q 2>/dev/null || true

desktop() {   # $1 = Exec line
    cat <<DESK
[Desktop Entry]
Type=Application
Name=LinuxThermals
GenericName=Temperature & Fan Monitor
Comment=Fan speeds and temperatures in the tray, with trend graphs
Exec=$1
Icon=linuxthermals
Terminal=false
Categories=System;Monitor;
Keywords=temperature;fan;rpm;sensors;cpu;gpu;
StartupNotify=false
StartupWMClass=linuxthermals
DESK
}

echo "==> Menu entry + autostart (XDG .desktop, no systemd unit)..."
mkdir -p "$(dirname "$APP_DESKTOP")" "$(dirname "$AUTOSTART")"
desktop "$LT_BIN" > "$APP_DESKTOP"
desktop "$LT_BIN --background" > "$AUTOSTART"

echo "==> Starting in the tray..."
setsid "$LT_BIN" --background > /dev/null 2>&1 < /dev/null &
disown
sleep 0.8
if pgrep -x linuxthermals > /dev/null; then
    echo "  → running (PID $(pgrep -x linuxthermals | head -1))"
else
    echo "  → not running; check ~/.local/share/linuxthermals/linuxthermals.log"
fi

cat <<DONE

LinuxThermals $VERSION installed.
  Hover the tray icon for current readings, click it for graphs.
  linuxthermals               open the window (starts it if needed)
  linuxthermals list          print every sensor with its key
  pkill -x linuxthermals      stop
Config: ~/.config/linuxthermals/config.json
Log:    ~/.local/share/linuxthermals/linuxthermals.log
DONE
