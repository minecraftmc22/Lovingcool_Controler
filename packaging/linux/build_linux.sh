#!/usr/bin/env bash
# 把 PyInstaller onedir 产物打成 Ubuntu .deb 与 Linux 便携 tar.gz
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
VERSION="${1:-$(python -c 'from app import __version__; print(__version__)')}"
ARCH="amd64"
PKG_NAME="lovingcool-controler"
APP_NAME="Lovingcool_Controler"
OUT="$ROOT/dist"
APP_DIR="$OUT/$APP_NAME"

if [ ! -x "$APP_DIR/$APP_NAME" ]; then
  echo "找不到 PyInstaller 产物:$APP_DIR/$APP_NAME" >&2
  exit 1
fi

echo "打包 Linux 便携版 ($APP_NAME $VERSION)..."
TAR_FILE="$OUT/${APP_NAME}-${VERSION}-linux-x64-portable.tar.gz"
rm -f "$TAR_FILE"
tar -C "$OUT" -czf "$TAR_FILE" "$APP_NAME"

echo "打包 Ubuntu deb ($PKG_NAME $VERSION)..."
PKG_ROOT="$ROOT/build/deb/${PKG_NAME}_${VERSION}_${ARCH}"
rm -rf "$PKG_ROOT"
mkdir -p "$PKG_ROOT/DEBIAN" \
         "$PKG_ROOT/usr/lib/lovingcool-controler" \
         "$PKG_ROOT/usr/bin" \
         "$PKG_ROOT/usr/share/applications" \
         "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps" \
         "$PKG_ROOT/usr/share/doc/$PKG_NAME"

cp -a "$APP_DIR/." "$PKG_ROOT/usr/lib/lovingcool-controler/"
chmod +x "$PKG_ROOT/usr/lib/lovingcool-controler/$APP_NAME"

cat > "$PKG_ROOT/usr/bin/$PKG_NAME" <<'WRAPPER'
#!/bin/sh
exec /usr/lib/lovingcool-controler/Lovingcool_Controler "$@"
WRAPPER
chmod +x "$PKG_ROOT/usr/bin/$PKG_NAME"

cp app/static/img/app.svg "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps/$PKG_NAME.svg"

cat > "$PKG_ROOT/usr/share/applications/$PKG_NAME.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Lovingcool_Controler
Comment=LOVINGCOOL MONITOR serial screen controller
Exec=$PKG_NAME
Icon=$PKG_NAME
Terminal=false
Categories=Utility;
DESKTOP

SIZE_BYTES="$(du -sb "$PKG_ROOT/usr" | cut -f1)"

cat > "$PKG_ROOT/DEBIAN/control" <<CONTROL
Package: $PKG_NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Minecraftmc22 <Minecraftmc22@users.noreply.github.com>
Installed-Size: $((SIZE_BYTES / 1024))
Depends: libc6 (>= 2.35), libgcc-s1, libstdc++6
Description: Lovingcool_Controler - LOVINGCOOL MONITOR serial screen controller
 Third-party Python/FastAPI controller for LOVINGCOOL MONITOR USB serial screens.
 Includes device control, image/GIF streaming, themes, plugins and a web UI.
CONTROL

DEB_FILE="$OUT/${APP_NAME}-${VERSION}-linux-${ARCH}.deb"
rm -f "$DEB_FILE"
dpkg-deb --build --root-owner-group "$PKG_ROOT" "$DEB_FILE"
echo "已生成:$TAR_FILE"
echo "已生成:$DEB_FILE"
