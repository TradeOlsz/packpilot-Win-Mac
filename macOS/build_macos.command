
#!/bin/bash
set -Eeuo pipefail

# ============================================================
# PackPilot v77.29 - Native macOS Build
# Apple Silicon (ARM64) + Intel (x86_64)
# ============================================================

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# ------------------------------------------------------------
# VERSION CHECK
# ------------------------------------------------------------

VERSION_FILE="PackPilot/VERSION.txt"

if [[ ! -f "$VERSION_FILE" ]]; then
    echo "ERROR: Brak pliku $VERSION_FILE"
    exit 1
fi

VERSION="$(tr -d '[:space:]' < "$VERSION_FILE")"

if [[ "$VERSION" != "77.29" ]]; then
    echo "ERROR: Nieoczekiwana wersja PackPilot: $VERSION"
    echo "Oczekiwana wersja: 77.29"
    exit 1
fi

# ------------------------------------------------------------
# NATIVE ARCHITECTURE
# ------------------------------------------------------------

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "ERROR: Ten skrypt wymaga macOS."
    exit 1
fi

ARCH="$(uname -m)"

case "$ARCH" in
    arm64)
        echo "Target: Apple Silicon ARM64"
        ;;
    x86_64)
        echo "Target: Intel x86_64"
        ;;
    *)
        echo "ERROR: Nieobsługiwana architektura: $ARCH"
        exit 1
        ;;
esac

echo ""
echo "=========================================="
echo " PackPilot $VERSION - macOS BUILD"
echo " Architecture: $ARCH"
echo "=========================================="
echo ""

# ------------------------------------------------------------
# CHECK REQUIRED TOOLS
# ------------------------------------------------------------

for TOOL in python3 sips iconutil hdiutil file lipo; do
    if ! command -v "$TOOL" >/dev/null 2>&1; then
        echo "ERROR: Brak wymaganego narzędzia: $TOOL"
        exit 1
    fi
done

# ------------------------------------------------------------
# CHECK SOURCE FILES
# ------------------------------------------------------------

for SOURCE in \
    branding/PackPilot.png \
    PackPilot/chrome_extension \
    packaging/build-requirements.txt \
    packaging/ApiloAutomat.spec
do
    if [[ ! -e "$SOURCE" ]]; then
        echo "ERROR: Brak wymaganego pliku lub folderu: $SOURCE"
        exit 1
    fi
done

# ------------------------------------------------------------
# PYTHON INFORMATION
# ------------------------------------------------------------

echo ""
echo "=== Checking Python ==="

python3 --version

python3 -c "
import sys
import platform

print('Python version:', sys.version)
print('Python architecture:', platform.machine())
print('Python executable:', sys.executable)
"

# ------------------------------------------------------------
# ENSURE TKINTER SUPPORT
# ------------------------------------------------------------

echo ""
echo "=========================================="
echo " CHECKING TKINTER SUPPORT"
echo "=========================================="

if ! python3 -c "import _tkinter; import tkinter" 2>/dev/null; then

    echo "Tkinter is missing."

    if [[ "$ARCH" != "arm64" ]]; then
        echo "ERROR: Tkinter is missing on Intel runner."
        echo "Check the Python installation."
        exit 1
    fi

    if ! command -v brew >/dev/null 2>&1; then
        echo "ERROR: Homebrew is not available on GetMac."
        exit 1
    fi

    PYTHON_VERSION="$(python3 -c \
        'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"

    echo "Detected Python: $PYTHON_VERSION"
    echo "Installing matching Tcl/Tk support..."

    brew install "python-tk@${PYTHON_VERSION}"

fi

# Verify Tkinter after installation.

if ! python3 -c "import _tkinter; import tkinter"; then
    echo "ERROR: Tkinter is still unavailable."
    echo "Python: $(python3 --version)"
    exit 1
fi

echo "Tkinter support confirmed."

# ------------------------------------------------------------
# CREATE NATIVE MACOS ICON
# ------------------------------------------------------------

echo ""
echo "=== Creating macOS icon ==="

ICONSET="branding/PackPilot.iconset"

rm -rf "$ICONSET"
mkdir -p "$ICONSET"

for SIZE in 16 32 128 256 512; do

    DOUBLE=$((SIZE * 2))

    sips -z "$SIZE" "$SIZE" \
        branding/PackPilot.png \
        --out "$ICONSET/icon_${SIZE}x${SIZE}.png" >/dev/null

    sips -z "$DOUBLE" "$DOUBLE" \
        branding/PackPilot.png \
        --out "$ICONSET/icon_${SIZE}x${SIZE}@2x.png" >/dev/null

done

iconutil -c icns "$ICONSET" -o branding/PackPilot.icns

rm -rf "$ICONSET"

echo "macOS icon created successfully."

# ------------------------------------------------------------
# PYTHON BUILD ENVIRONMENT
# ------------------------------------------------------------

echo ""
echo "=== Preparing Python environment ==="

BUILD_VENV=".build-venv"

rm -rf "$BUILD_VENV"

python3 -m venv "$BUILD_VENV"

source "$BUILD_VENV/bin/activate"

python --version

# Verify Tkinter inside virtual environment.

echo ""
echo "=== Verifying Tkinter in virtual environment ==="

python -c "import _tkinter; import tkinter"

echo "Tkinter available inside build environment."

# ------------------------------------------------------------
# INSTALL PINNED PIP
# ------------------------------------------------------------

echo ""
echo "=== Installing pinned pip 25.0.1 ==="

python -m pip install \
    --no-cache-dir \
    "pip==25.0.1"

python -m pip --version

# ------------------------------------------------------------
# PIP DIAGNOSTICS
# ------------------------------------------------------------

echo ""
echo "=========================================="
echo " PIP CONFIGURATION DIAGNOSTICS"
echo "=========================================="

echo ""
echo "=== Python information ==="

python -c "
import sys
import platform

print('Python:', sys.version)
print('Architecture:', platform.machine())
print('Executable:', sys.executable)
"

echo ""
echo "=== Pip configuration ==="

python -m pip config debug 2>&1 | python -c '
import sys, re
for line in sys.stdin:
    line = re.sub(r"(https?://)[^/@\s]+@", r"\1[REDACTED]@", line)
    line = re.sub(r"(?i)(password|token|secret|api[_-]?key)(\s*[=:]\s*)\S+", r"\1\2[REDACTED]", line)
    print(line, end="")
'

echo ""
echo "=== Pip-related environment variable names ==="

env | cut -d= -f1 | grep -E '^(PIP|UV)_' || true

echo ""
echo "=== Build requirements ==="

cat packaging/build-requirements.txt

echo ""
echo "=== End of diagnostics ==="

# ------------------------------------------------------------
# INSTALL BUILD REQUIREMENTS
# ------------------------------------------------------------

echo ""
echo "=== Installing PackPilot build requirements ==="

env \
    -u PIP_REQUIRE_HASHES \
    -u PIP_INDEX_URL \
    -u PIP_EXTRA_INDEX_URL \
    PIP_CONFIG_FILE=/dev/null \
    python -m pip install \
    --no-cache-dir \
    --index-url https://pypi.org/simple \
    -r packaging/build-requirements.txt

echo "Build requirements installed successfully."

# ------------------------------------------------------------
# VERIFY BUILD REQUIREMENTS
# ------------------------------------------------------------

echo ""
echo "=== Verifying installed dependencies ==="

python -m pip check

python -c "
import _tkinter
import tkinter
import PyInstaller
import PIL
import customtkinter
import ttkbootstrap
import openpyxl
import xlrd

print('All PackPilot build dependencies imported successfully.')
"

# ------------------------------------------------------------
# BUILD PACKPILOT APPLICATION
# ------------------------------------------------------------

echo ""
echo "=== Building PackPilot $VERSION ==="

export PACKPILOT_TARGET_ARCH="$ARCH"

python -m PyInstaller \
    --noconfirm \
    --clean \
    packaging/ApiloAutomat.spec

APP="dist/PackPilot.app"

if [[ ! -d "$APP" ]]; then
    echo "ERROR: Nie znaleziono aplikacji:"
    echo "$APP"
    exit 1
fi

# ------------------------------------------------------------
# CHROME EXTENSION
# ------------------------------------------------------------

echo ""
echo "=== Installing Chrome extension ==="

mkdir -p "$APP/Contents/Resources"

rm -rf "$APP/Contents/Resources/chrome_extension"

cp -R \
    "PackPilot/chrome_extension" \
    "$APP/Contents/Resources/chrome_extension"

if [[ ! -d "$APP/Contents/Resources/chrome_extension" ]]; then
    echo "ERROR: Chrome extension was not copied."
    exit 1
fi

echo "Chrome extension included successfully."

# ------------------------------------------------------------
# VERIFY EXECUTABLE ARCHITECTURE
# ------------------------------------------------------------

echo ""
echo "=== Verifying executable ==="

EXECUTABLE="$APP/Contents/MacOS/PackPilot"

if [[ ! -f "$EXECUTABLE" ]]; then
    echo "ERROR: Brak pliku wykonywalnego:"
    echo "$EXECUTABLE"
    exit 1
fi

file "$EXECUTABLE"

lipo "$EXECUTABLE" -verify_arch "$ARCH"

echo "Architecture verification successful: $ARCH"

# ------------------------------------------------------------
# CREATE DMG
# ------------------------------------------------------------

echo ""
echo "=== Creating DMG installer ==="

DMG="dist/PackPilot_${VERSION}_macOS_${ARCH}.dmg"

rm -f "$DMG"

hdiutil create \
    -volname "PackPilot" \
    -srcfolder "$APP" \
    -ov \
    -format UDZO \
    "$DMG"

# ------------------------------------------------------------
# VERIFY DMG
# ------------------------------------------------------------

echo ""
echo "=== Verifying DMG ==="

if [[ ! -f "$DMG" ]]; then
    echo "ERROR: DMG was not created."
    exit 1
fi

hdiutil verify "$DMG"

echo ""
echo "=========================================="
echo " BUILD COMPLETED SUCCESSFULLY"
echo "=========================================="
echo ""
echo "Version: $VERSION"
echo "Architecture: $ARCH"
echo "DMG: $DMG"
echo ""

ls -lh "$DMG"

echo ""
echo "NOTE:"
echo "Application is not signed with Developer ID"
echo "and has not been notarized."
echo ""
echo "PackPilot $VERSION build finished."
