# build.spec - PyInstaller configuration for PharmAssist
#
# Build ON a Windows machine (PyInstaller does not cross-compile):
#   pip install -r requirements.txt
#   pyinstaller build.spec
#
# Output: dist/PharmAssist/PharmAssist.exe  (folder build - faster startup)
# For a single-file exe instead, change EXE(... to add `onefile=True`
# considerations noted below.

import os
import sys

from PyInstaller.utils.hooks import collect_submodules

# The app's own packages (ui/, utils/) must be importable while the spec
# runs, whether PyInstaller was started as `pyinstaller build.spec` or
# `python -m PyInstaller build.spec` (only the second puts the current folder
# on sys.path). Without this, collect_submodules('ui') silently finds nothing
# and the .exe crashes after sign-in.
sys.path.insert(0, SPECPATH)

block_cipher = None

# ui/main_window.py imports each screen by name at runtime (importlib), which
# PyInstaller's static analysis can't see -- without this the .exe opens to a
# crash as soon as you log in. Collect every ui/ and utils/ module explicitly.
APP_HIDDEN_IMPORTS = collect_submodules('ui') + collect_submodules('utils') + ['selftest']
if len([m for m in APP_HIDDEN_IMPORTS if m.startswith('ui.')]) < 15:
    raise SystemExit("build.spec: couldn't find the ui/ screens -- run PyInstaller from the medbill_pro folder")

a = Analysis(
    ['main.py'],
    pathex=[SPECPATH],
    binaries=[],
    datas=[
        ('schema.sql', '.'),   # DB schema must ship alongside the exe
        ('assets', 'assets'),  # logo/icon images + assets/ui/*.svg arrows used by the stylesheet
    ],
    hiddenimports=[
        'reportlab.graphics.barcode',
        'PySide6.QtSvg',   # sidebar/button icons are rendered from SVG (ui/icons.py)
        'PySide6.QtPdf', 'PySide6.QtPrintSupport',   # direct invoice printing (utils/printing.py)
        'openpyxl',
    ] + collect_submodules('reportlab.graphics.barcode')   # UPI QR on invoices; reportlab loads these by name
      + APP_HIDDEN_IMPORTS,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PharmAssist',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # no terminal window
    icon='assets/icon.ico',
    version='installer/version_info.txt',  # name/description shown in Task Manager and file properties  # branded PharmAssist icon (shows in taskbar, exe, shortcuts)
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='PharmAssist',
)
