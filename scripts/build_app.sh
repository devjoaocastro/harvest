#!/usr/bin/env bash
# build_app.sh — Builds Harvest.app bundle for macOS
# Usage: bash scripts/build_app.sh
# Output: dist/Harvest.app

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/dist/Harvest.app"
CONTENTS="$APP/Contents"
MACOS="$CONTENTS/MacOS"
RESOURCES="$CONTENTS/Resources"
HARVEST_BIN="$(which harvest-app 2>/dev/null || echo "$HOME/.local/bin/harvest-app")"

echo "🌾  Building Harvest.app..."

# ── Clean ────────────────────────────────────────────────────────────────────
rm -rf "$APP"
mkdir -p "$MACOS" "$RESOURCES"

# ── Launcher script ──────────────────────────────────────────────────────────
cat > "$MACOS/Harvest" << 'LAUNCHER'
#!/usr/bin/env bash
# Harvest.app launcher — finds and runs harvest-app
export PATH="$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:$PATH"
exec harvest-app "$@"
LAUNCHER
chmod +x "$MACOS/Harvest"

# ── Copy icon ────────────────────────────────────────────────────────────────
if [ -f "$ROOT/assets/harvest.icns" ]; then
    cp "$ROOT/assets/harvest.icns" "$RESOURCES/harvest.icns"
    ICON_REF="<key>CFBundleIconFile</key><string>harvest</string>"
else
    ICON_REF=""
fi

# ── Info.plist ───────────────────────────────────────────────────────────────
cat > "$CONTENTS/Info.plist" << PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>Harvest</string>
    <key>CFBundleDisplayName</key>
    <string>Harvest</string>
    <key>CFBundleIdentifier</key>
    <string>com.devjoaocastro.harvest</string>
    <key>CFBundleVersion</key>
    <string>0.1.0</string>
    <key>CFBundleShortVersionString</key>
    <string>0.1.0</string>
    <key>CFBundleExecutable</key>
    <string>Harvest</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleSignature</key>
    <string>????</string>
    $ICON_REF
    <!-- Menu bar only — no Dock icon, lives in status bar like companion -->
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>NSPasteboardUsageDescription</key>
    <string>Harvest reads URLs from your clipboard to extract and analyse content.</string>
    <key>NSAppleEventsUsageDescription</key>
    <string>Harvest uses AppleEvents to open Terminal windows.</string>
</dict>
</plist>
PLIST

# ── PkgInfo ──────────────────────────────────────────────────────────────────
echo -n "APPL????" > "$CONTENTS/PkgInfo"

# ── Done ─────────────────────────────────────────────────────────────────────
echo ""
echo "  ✓  Built: $APP"
echo ""
echo "  Install to Applications:"
echo "     cp -r \"$APP\" /Applications/"
echo ""
echo "  Or open directly:"
echo "     open \"$APP\""
echo ""
echo "  Add to Login Items:"
echo "     System Settings → General → Login Items → Add Harvest"
echo ""
