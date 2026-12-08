# PyInstaller spec for the macOS app bundle.
#
#   pyinstaller packaging/unreal2unity.spec --noconfirm
#
# Produces dist/Unreal2Unity.app. `packaging/build_dmg.sh` wraps that into a
# .dmg. Run from the repository root.
#
# IMPORTANT: build with a Python whose Tkinter is Tk **8.6 or newer**. macOS
# system Python ships Tk 8.5, which is deprecated and hangs on current macOS —
# a bundle built against it produces a window that never draws. See
# packaging/README.md.

import os
import sys

block_cipher = None
ROOT = os.path.abspath(os.getcwd())

# The Unity editor scripts are shipped inside the app and copied into each
# generated .unitypackage, so a user never has to find them separately.
datas = [(os.path.join(ROOT, "unity"), "unity")]

# Optional asset libraries: drop .utx packages into unreal2unity/textures/,
# .uax/.umx into unreal2unity/sounds/ and .u into unreal2unity/scripts/ before
# building, and they travel with the app — so the end user needs no UT99
# install to get textured, audible maps with decorations.
#
# U2U_LITE=1 leaves them out. The converter is identical either way; a lite
# build simply finds its assets in the user's own UT99 installation instead.
if os.environ.get("U2U_LITE") != "1":
    for _folder in ("textures", "sounds", "scripts"):
        _path = os.path.join(ROOT, "unreal2unity", _folder)
        if os.path.isdir(_path) and os.listdir(_path):
            datas.append((_path, f"unreal2unity/{_folder}"))

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=["unreal2unity", "unreal2unity.gui", "unreal2unity.cli"],
    hookspath=[],
    runtime_hooks=[],
    # Trim the bundle: the converter is stdlib-only and needs none of these.
    excludes=["numpy", "PIL", "matplotlib", "pytest", "setuptools", "pip",
              "unittest", "pydoc", "test"],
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
    name="Unreal2Unity",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # windowed app, no terminal
    disable_windowed_traceback=False,
    target_arch=None,       # inherits the building Python's architecture
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Unreal2Unity",
)

app = BUNDLE(
    coll,
    name="Unreal2Unity.app",
    icon=None,
    bundle_identifier="uk.co.dreadlabs.unreal2unity",
    info_plist={
        "CFBundleName": "Unreal2Unity",
        "CFBundleDisplayName": "Unreal → Unity Map Converter",
        "CFBundleShortVersionString": "0.3.0",
        "CFBundleVersion": "0.3.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "11.0",
        "NSHumanReadableCopyright": "MIT licensed",
        # Lets a map be opened *with* the app (Finder "Open With", or dropping
        # a file on the Dock icon). Tk delivers these via ::tk::mac::OpenDocument,
        # which unreal2unity/gui.py handles.
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": "Unreal map",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.data"],
                "CFBundleTypeExtensions": ["unr", "unl", "t3d"],
            }
        ],
    },
)
