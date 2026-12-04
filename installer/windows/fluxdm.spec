# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec building FluxDM.exe (GUI) and fluxdm-native-host.exe (stdio)."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parents[1]
DESKTOP = ROOT / "desktop"

a_gui = Analysis(
    [str(DESKTOP / "main.py")],
    pathex=[str(DESKTOP)],
    binaries=[],
    datas=[
        (str(DESKTOP / "migrations"), "migrations"),
        (str(DESKTOP / "alembic.ini"), "."),
        (str(DESKTOP / "ui" / "assets"), "ui/assets"),
    ],
    hiddenimports=[
        "logging.config",
        "sqlalchemy.sql.default_comparator",
        "ttkbootstrap",
        "PIL._tkinter_finder",
        "pystray._win32",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz_gui = PYZ(a_gui.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="FluxDM",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=str(DESKTOP / "ui" / "assets" / "fluxdm.ico"),
)

a_host = Analysis(
    [str(DESKTOP / "native_host" / "host.py")],
    pathex=[str(DESKTOP)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "ttkbootstrap", "PIL", "sqlalchemy", "alembic"],
    noarchive=False,
)

pyz_host = PYZ(a_host.pure)

exe_host = EXE(
    pyz_host,
    a_host.scripts,
    [],
    exclude_binaries=True,
    name="fluxdm-native-host",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    icon=str(DESKTOP / "ui" / "assets" / "fluxdm.ico"),
)

coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    exe_host,
    a_host.binaries,
    a_host.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="FluxDM",
)
