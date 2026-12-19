# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: --onedir, manifest requireAdministrator, đóng gói model OCR + tài nguyên.

Build:  pyinstaller --noconfirm --clean fco_autoenhance.spec
Kết quả: dist/FCO_AutoEnhance/FCO_AutoEnhance.exe
"""

import sys

from PyInstaller.utils.hooks import collect_all

datas = [("config/default_config.json", "config"), ("assets", "assets")]
binaries = []
hiddenimports = ["mss.windows"] if sys.platform == "win32" else []

# Gói có dữ liệu/DLL đi kèm (model .onnx, config.yaml, onnxruntime DLL, windows_capture .pyd)
for pkg in ("rapidocr_onnxruntime", "onnxruntime", "windows_capture"):
    try:
        d, b, h = collect_all(pkg)
    except Exception as exc:  # gói không có trên nền tảng này (vd windows_capture trên Linux)
        print(f"[spec] bỏ qua {pkg}: {exc}")
        continue
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "notebook"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FCO_AutoEnhance",
    debug=False,
    strip=False,
    upx=False,
    console=False,        # ứng dụng cửa sổ; selftest ghi báo cáo ra file
    uac_admin=True,       # manifest requireAdministrator: Windows tự hiện UAC khi mở
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="FCO_AutoEnhance",
)
