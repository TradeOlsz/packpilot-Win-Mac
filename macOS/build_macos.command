#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VERSION="$(tr -d '[:space:]' < PackPilot/VERSION.txt)"
if [[ "$VERSION" != "77.29" ]]; then
  echo "Nieoczekiwana wersja PackPilot: $VERSION (oczekiwano 77.29)."
  exit 1
fi

ARCH="$(uname -m)"
case "$ARCH" in
  arm64|x86_64) ;;
  *) echo "Nieobsługiwana architektura macOS: $ARCH"; exit 1 ;;
esac

echo "=== PackPilot ${VERSION} — budowanie macOS ($ARCH) ==="

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Ten skrypt musi być uruchomiony na macOS."
  exit 1
fi

command -v python3 >/dev/null || { echo "Brak Python 3. Zainstaluj Python 3.11+."; exit 1; }
command -v sips >/dev/null || { echo "Brak narzędzia sips."; exit 1; }
command -v iconutil >/dev/null || { echo "Brak narzędzia iconutil."; exit 1; }
command -v hdiutil >/dev/null || { echo "Brak narzędzia hdiutil."; exit 1; }

# Build the native macOS .icns file from the repository's PackPilot PNG icon.
ICONSET="branding/PackPilot.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" branding/PackPilot.png --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" branding/PackPilot.png --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o branding/PackPilot.icns
rm -rf "$ICONSET"

python3 -m venv .build-venv
source .build-venv/bin/activate
python -m pip install --upgrade "pip==25.0.1"
python -m pip install -r packaging/build-requirements.txt
PACKPILOT_TARGET_ARCH="$ARCH" python -m PyInstaller --noconfirm --clean packaging/ApiloAutomat.spec
APP="dist/PackPilot.app"
if [ ! -d "$APP" ]; then
  echo "Nie znaleziono aplikacji .app po budowaniu."
  exit 1
fi

# The spec already bundles this extension in Contents/Resources.
# Copy it explicitly as a defensive check using the current source path.
mkdir -p "$APP/Contents/Resources"
rm -rf "$APP/Contents/Resources/chrome_extension"
cp -R "PackPilot/chrome_extension" "$APP/Contents/Resources/chrome_extension"

# Verify that the main executable exists and matches this runner architecture.
EXECUTABLE="$APP/Contents/MacOS/PackPilot"
if [ ! -f "$EXECUTABLE" ]; then
  echo "Nie znaleziono pliku wykonywalnego: $EXECUTABLE"
  exit 1
fi
file "$EXECUTABLE"
lipo "$EXECUTABLE" -verify_arch "$ARCH"

DMG="dist/PackPilot_${VERSION}_macOS_${ARCH}.dmg"
rm -f "$DMG"
hdiutil create -volname "PackPilot" -srcfolder "$APP" -ov -format UDZO "$DMG"
echo "Gotowe: $DMG"
echo "Uwaga: aplikacja nie jest jeszcze podpisana certyfikatem Developer ID ani notaryzowana."
