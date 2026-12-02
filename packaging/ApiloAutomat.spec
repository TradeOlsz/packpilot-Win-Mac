# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import os
import sys
from PyInstaller.utils.hooks import collect_all

# The spec lives in <project root>/packaging. Resolve the project root
# from the actual current repository layout.
SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parent
SRC = ROOT / "PackPilot"

required_paths = [
    SRC / "apilo_automat.py",
    SRC / "chrome_extension",
    ROOT / "branding" / "PackPilot.ico",
    ROOT / "branding" / "PackPilot.png",
    ROOT / "branding" / "carriers",
]
missing = [str(path) for path in required_paths if not path.exists()]
if missing:
    raise FileNotFoundError(
        "Brak wymaganych plikow PackPilot:\n" + "\n".join(missing)
    )

ICON = ROOT / "branding" / "PackPilot.ico"
MAC_ICON = ROOT / "branding" / "PackPilot.icns"
PNG_ICON = ROOT / "branding" / "PackPilot.png"

# Collect UI libraries, submodules and theme/image resources.
ttk_datas, ttk_binaries, ttk_hiddenimports = collect_all("ttkbootstrap")
ctk_datas, ctk_binaries, ctk_hiddenimports = collect_all("customtkinter")

# Keep the Chrome extension and carrier artwork at the paths expected by
# apilo_automat.py in both Windows builds and macOS app bundles.
datas = (
    [
        (str(SRC / "chrome_extension"), "chrome_extension"),
        (str(ROOT / "branding" / "carriers"), "branding/carriers"),
        (str(PNG_ICON), "."),
    ]
    + ttk_datas
    + ctk_datas
)

a = Analysis(
    [str(SRC / "apilo_automat.py")],
    pathex=[str(SRC)],
    binaries=ttk_binaries + ctk_binaries,
    datas=datas,
    hiddenimports=["openpyxl", "xlrd", "http.server"]
        + ttk_hiddenimports + ctk_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PackPilot",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON) if sys.platform == "win32" else None,
    target_arch=(
        os.environ.get("PACKPILOT_TARGET_ARCH")
        if sys.platform == "darwin" else None
    ),
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        a.binaries,
        a.datas,
        name="PackPilot.app",
        icon=str(MAC_ICON) if MAC_ICON.exists() else None,
        bundle_identifier="pl.packpilot.app",
    )
else:
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="PackPilot",
    )
