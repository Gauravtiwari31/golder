#!/bin/bash
# One-time setup on a Mac: Python, packages, rclone and Golder.app. No admin password needed.
# Run it again to update. Afterwards this folder is no longer needed.
#   bash install-mac.sh
set -euo pipefail
cd "$(dirname "$0")"
[ "$(uname)" = Darwin ] || { echo "This script is for macOS. On Windows use install.ps1."; exit 1; }
umask 077

DATA="${TGVAULT_HOME:-$HOME/.tgvault}"
APP="$HOME/Applications/Golder.app"
UV_VERSION=0.12.0
RCLONE_VERSION=1.76.1
if [ "$(uname -m)" = arm64 ]; then
  ARCH=arm64; SUM=f8a11796fca19cf93e8f2ea9975c63ce976b48975af3f3ccf734441479eac292
else
  ARCH=amd64; SUM=e87e6578a46f1f4fc6c47f06cc998b738c6ef4499ead8409f1a85fef63386213
fi

if pgrep -f "tgvault[.]shell" >/dev/null; then
  echo "Golder is running. Quit it first (menu bar icon, Quit), then run this again."; exit 1
fi
mkdir -p "$DATA/bin"

# uv brings its own Python, so the Mac's old one does not matter. Everything stays inside $DATA.
export UV_PYTHON_INSTALL_DIR="$DATA/python"
if ! "$DATA/bin/uv" --version 2>/dev/null | grep -qF "$UV_VERSION"; then
  echo "Downloading uv $UV_VERSION"
  curl -fsSL "https://astral.sh/uv/$UV_VERSION/install.sh" | UV_UNMANAGED_INSTALL="$DATA/bin" sh >/dev/null
fi
echo "Installing Python and packages, this takes a few minutes the first time"
"$DATA/bin/uv" venv --quiet --allow-existing --managed-python --python 3.12 "$DATA/env"
"$DATA/bin/uv" pip install --python "$DATA/env/bin/python" --reinstall-package tgvault ".[fast,app]"

if ! "$DATA/bin/rclone" version 2>/dev/null | grep -qF "v$RCLONE_VERSION"; then
  echo "Downloading rclone $RCLONE_VERSION (about 33 MB)"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  curl -fL --progress-bar -o "$TMP/rclone.zip" \
    "https://downloads.rclone.org/v$RCLONE_VERSION/rclone-v$RCLONE_VERSION-osx-$ARCH.zip"
  echo "$SUM  $TMP/rclone.zip" | shasum -a 256 -c - >/dev/null || { echo "The rclone download is damaged. Try again."; exit 1; }
  unzip -qojd "$TMP" "$TMP/rclone.zip" '*/rclone'
  chmod 755 "$TMP/rclone"
  mv -f "$TMP/rclone" "$DATA/bin/rclone"
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
sips -s format icns tgvault/ui/icon.png --out "$APP/Contents/Resources/icon.icns" >/dev/null
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Golder</string>
  <key>CFBundleIdentifier</key><string>app.golder</string>
  <key>CFBundleExecutable</key><string>Golder</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
printf '#!/bin/sh\nexport TGVAULT_HOME=%q\nexec %q -m tgvault.shell "$@"\n' "$DATA" "$DATA/env/bin/python" > "$APP/Contents/MacOS/Golder"
chmod -R u+rwX,go+rX "$APP"
chmod 755 "$APP/Contents/MacOS/Golder"
touch "$APP"

echo "Done. Golder is in your Applications folder ($APP)."
[ "${1:-}" = --no-start ] || open "$APP"
