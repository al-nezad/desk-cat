#!/usr/bin/env bash
# Build a .deb from the PyInstaller one-file binary.
# Usage: packaging/build_deb.sh <version> <path-to-binary> <output.deb>
set -euo pipefail
VERSION="$1"; BIN="$2"; OUT="$3"
ARCH="$(dpkg --print-architecture)"
ROOT="$(mktemp -d)"

install -Dm755 "$BIN" "$ROOT/opt/desk-cat/desk-cat"
mkdir -p "$ROOT/usr/bin"
ln -s /opt/desk-cat/desk-cat "$ROOT/usr/bin/desk-cat"

install -Dm644 /dev/stdin "$ROOT/usr/share/applications/desk-cat.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Desk Cat
Comment=A desktop cat that types along with your keyboard
Exec=desk-cat
Terminal=false
Categories=Utility;
EOF

mkdir -p "$ROOT/DEBIAN"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: desk-cat
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: al-nezad <344076348+al-nezad@users.noreply.github.com>
Homepage: https://github.com/al-nezad/desk-cat
Description: Desk Cat desktop pet (experimental Linux build)
 A cat that sits on your screen and types along with your keyboard.
 EXPERIMENTAL: Desk Cat currently uses Windows-only APIs. This package installs
 but the app does not run on Linux yet.
EOF

dpkg-deb --build --root-owner-group "$ROOT" "$OUT"
dpkg-deb --info "$OUT"
dpkg-deb --contents "$OUT"
