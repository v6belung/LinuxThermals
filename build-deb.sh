#!/usr/bin/env bash
# Build a .deb package.  Usage: bash build-deb.sh [version]
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

VERSION=${1:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' linuxthermals/__init__.py)}
PKG="linuxthermals_${VERSION}_all"
echo "==> Building ${PKG}.deb"
rm -rf "$PKG"

install -d "$PKG/DEBIAN" "$PKG/usr/lib/linuxthermals" "$PKG/usr/bin" \
    "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/scalable/apps" \
    "$PKG/etc/xdg/autostart"

cp -r linuxthermals "$PKG/usr/lib/linuxthermals/"
find "$PKG" -name __pycache__ -prune -exec rm -rf {} +
cp linuxthermals/data/linuxthermals.svg "$PKG/usr/share/icons/hicolor/scalable/apps/"

# `python3 -m` puts the CWD first on sys.path, so a json.py in the user's
# current directory would be imported: cd / first (no path arguments to break).
cat > "$PKG/usr/bin/linuxthermals" <<'LAUNCH'
#!/usr/bin/env bash
export PYTHONPATH=/usr/lib/linuxthermals${PYTHONPATH:+:$PYTHONPATH}
cd / || exit 1
exec python3 -m linuxthermals "$@"
LAUNCH
chmod 755 "$PKG/usr/bin/linuxthermals"

desktop() {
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
desktop "linuxthermals" > "$PKG/usr/share/applications/linuxthermals.desktop"
desktop "linuxthermals --background" > "$PKG/etc/xdg/autostart/linuxthermals.desktop"

cat > "$PKG/DEBIAN/control" <<CTRL
Package: linuxthermals
Version: ${VERSION}
Architecture: all
Maintainer: v6belung <288729508+v6belung@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-xapp-1.0
Recommends: lm-sensors
Section: utils
Priority: optional
Description: Fan speed and temperature tray monitor with trend graphs
 Shows CPU, GPU, board, RAM and NVMe temperatures and fan speeds in a tray
 tooltip; a click opens per-unit graphs (5 min to 24 h). Reads hwmon and
 NVIDIA NVML directly, no daemons or root needed.
CTRL

cat > "$PKG/DEBIAN/postinst" <<'POST'
#!/bin/bash
set -e
gtk-update-icon-cache /usr/share/icons/hicolor --ignore-theme-index -q 2>/dev/null || true
POST
cat > "$PKG/DEBIAN/prerm" <<'PRERM'
#!/bin/bash
pkill -x linuxthermals 2>/dev/null || true
exit 0
PRERM
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm"

dpkg-deb --build --root-owner-group "$PKG"
rm -rf "$PKG"
echo "==> Done: ${PKG}.deb"
