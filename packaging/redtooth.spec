# PyInstaller spec for the desktop app. Build from the packaging folder:
#   pyinstaller redtooth.spec --noconfirm
# Produces dist/Redtooth/ with RedtoothApp (no console) and redtooth (console), sharing one set of files,
# and on macOS also dist/Redtooth.app (a menu-bar app; blueutil and SwitchAudioSource are added by the workflow).
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = collect_data_files("redtooth")
hiddenimports = collect_submodules("redtooth")
binaries = []
for pkg in ("onnxruntime", "tokenizers", "pptx", "docx", "pypdf", "reportlab", "sqlite_vec", "aiohttp", "PIL",
            "pystray", "Xlib", "pycaw", "comtypes", "win11toast", "winrt",
            "objc", "AppKit", "Foundation", "Quartz", "PyObjCTools"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["entry.py"],
    pathex=[".."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest", "IPython"],
)
pyz = PYZ(a.pure)
MAC = sys.platform == "darwin"
common = dict(exclude_binaries=True, debug=False, strip=False, upx=False, icon="redtooth.icns" if MAC else "redtooth.ico")
app = EXE(pyz, a.scripts, [], name="RedtoothApp", console=False, **common)
cli = EXE(pyz, a.scripts, [], name="redtooth", console=True, **common)
coll = COLLECT(app, cli, a.binaries, a.datas, strip=False, upx=False, name="Redtooth")

if MAC:
    VERSION = __import__("os").environ.get("REDTOOTH_VERSION", "0.0.0")
    BUNDLE(
        coll,
        name="Redtooth.app",
        icon="redtooth.icns",
        bundle_identifier="app.redtooth.desktop",
        version=VERSION,
        info_plist={
            "CFBundleExecutable": "RedtoothApp",
            "CFBundleDisplayName": "Redtooth",
            "CFBundleShortVersionString": VERSION,
            "LSUIElement": True,  # lives in the menu bar, not the Dock
            "NSHighResolutionCapable": True,
            "NSBluetoothAlwaysUsageDescription": "Redtooth connects, pairs and checks your Bluetooth devices when you ask it to.",
            "NSLocalNetworkUsageDescription": "Redtooth sends files directly to your other devices on this network.",
            "NSDocumentsFolderUsageDescription": "Redtooth finds the file you describe. Your files never leave this Mac.",
            "NSDesktopFolderUsageDescription": "Redtooth finds the file you describe. Your files never leave this Mac.",
            "NSDownloadsFolderUsageDescription": "Redtooth finds the file you describe. Your files never leave this Mac.",
        },
    )
