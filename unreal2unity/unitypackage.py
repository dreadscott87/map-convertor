"""Write a ``.unitypackage`` so a converted map imports into Unity in one step.

A ``.unitypackage`` is just a **gzipped tar**. Each asset is stored under a
directory named after its GUID::

    <guid>/asset       the file's bytes  (omitted for folders)
    <guid>/asset.meta  the Unity .meta, whose `guid:` must match the directory
    <guid>/pathname    the project-relative destination, e.g. Assets/Foo/bar.obj

Unity reads ``pathname`` to decide where the asset lands and ``asset.meta`` for
its GUID, then runs its normal import pipeline to fill in importer settings. The
metas written here therefore carry only ``fileFormatVersion`` and ``guid`` (plus
``folderAsset`` for directories) and let Unity generate the rest — hand-writing
a full ``TextureImporter``/``ModelImporter`` block would be far more fragile
across Unity versions than letting Unity produce its own.

GUIDs are derived from the destination path, so re-importing an updated package
overwrites the same assets instead of duplicating them.

Everything here is stdlib (:mod:`tarfile`, :mod:`gzip`, :mod:`hashlib`).
"""

from __future__ import annotations

import hashlib
import io
import os
import posixpath
import sys
import tarfile
import time

ASSETS_ROOT = "Assets"

# Files that should never be shipped inside a package.
_SKIP_NAMES = {".DS_Store", "Thumbs.db"}


def guid_for(path: str) -> str:
    """A stable 32-hex-character GUID for a project-relative asset path."""
    return hashlib.md5(path.encode("utf-8")).hexdigest()


# Unity keeps whatever .meta a package ships and only generates one when it is
# absent — so anything the defaults get wrong has to be stated here.
#
# Textures need `textureShape: 1` (Texture2D) explicitly. Left to its own
# devices Unity guesses the shape from the aspect ratio and reads a 2:1 image
# (128x256, 256x128 — common for UT wall textures) as a lat-long panorama,
# importing it as a Cubemap. The material then fails to bind it:
#   "Error assigning CUBE texture to 2D texture property '_MainTex'"
# `wrapU/wrapV: 0` is Repeat, which is what Unreal surfaces expect: UVs
# routinely run past 0..1 to tile a texture across a large face.
_TEXTURE_META = """TextureImporter:
  serializedVersion: 13
  textureShape: 1
  alphaIsTransparency: 1
  wrapU: 0
  wrapV: 0
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 1
    wrapU: 0
    wrapV: 0
"""


def _meta(guid: str, is_folder: bool, path: str = "") -> bytes:
    lines = ["fileFormatVersion: 2", f"guid: {guid}"]
    if is_folder:
        lines.append("folderAsset: yes")
    body = ""
    if not is_folder and path.lower().endswith(".png"):
        body = _TEXTURE_META
    text = "\n".join(lines) + "\n" + body
    return text.encode("utf-8")


def _parents(path: str):
    """Every intermediate folder of ``Assets/a/b/c.txt``, outermost first.

    ``Assets`` itself is skipped: it is the project root, which Unity owns and
    which has no ``.meta`` of its own.
    """
    parts = path.split("/")[:-1]
    for i in range(1, len(parts) + 1):
        folder = "/".join(parts[:i])
        if folder != ASSETS_ROOT:
            yield folder


class Builder:
    """Collects assets, then writes them out as a ``.unitypackage``."""

    def __init__(self):
        self._assets = {}          # project path -> bytes
        self._folders = set()

    def add_bytes(self, project_path: str, data: bytes) -> None:
        project_path = project_path.replace(os.sep, "/").strip("/")
        if os.path.basename(project_path) in _SKIP_NAMES:
            return
        self._assets[project_path] = data
        for folder in _parents(project_path):
            self._folders.add(folder)

    def add_file(self, project_path: str, source: str) -> None:
        with open(source, "rb") as fh:
            self.add_bytes(project_path, fh.read())

    def add_tree(self, project_dir: str, source_dir: str) -> None:
        """Add a directory recursively, preserving its structure."""
        for root, dirs, files in os.walk(source_dir):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel_root = os.path.relpath(root, source_dir)
            for name in sorted(files):
                if name in _SKIP_NAMES or name.startswith("."):
                    continue
                rel = name if rel_root == "." else os.path.join(rel_root, name)
                self.add_file(posixpath.join(project_dir, rel.replace(os.sep, "/")),
                              os.path.join(root, name))

    def __len__(self) -> int:
        return len(self._assets)

    def write(self, out_path: str) -> str:
        """Write the package. Returns ``out_path``."""
        mtime = int(time.time())

        def entry(tar, name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = mtime
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))

        with tarfile.open(out_path, "w:gz") as tar:
            for folder in sorted(self._folders):
                guid = guid_for(folder)
                entry(tar, f"{guid}/pathname", folder.encode("utf-8"))
                entry(tar, f"{guid}/asset.meta", _meta(guid, True, folder))
            for path in sorted(self._assets):
                guid = guid_for(path)
                entry(tar, f"{guid}/pathname", path.encode("utf-8"))
                entry(tar, f"{guid}/asset", self._assets[path])
                entry(tar, f"{guid}/asset.meta", _meta(guid, False, path))
        return out_path


def _unity_scripts_dir() -> str:
    """Locate the bundled Unity ``.cs`` files.

    Works both from a source checkout and from inside a PyInstaller bundle,
    where data files land under ``sys._MEIPASS``.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "unity"),   # frozen app
        os.path.join(here, "unity"),                           # installed copy
        os.path.join(os.path.dirname(here), "unity"),          # source checkout
    ]
    for path in candidates:
        if path and os.path.isdir(path):
            return path
    return ""


def build_for_output(out_dir: str, map_name: str, package_path: str,
                     root: str = "Unreal2Unity") -> tuple:
    """Bundle a converted map plus the Unity scripts into one ``.unitypackage``.

    Layout inside the package::

        Assets/<root>/<map_name>/    geometry.obj, skybox.obj, .mtl, textures/…
        Assets/<root>/Editor/        Unreal2UnityImporter.cs   (editor-only)
        Assets/<root>/               Unreal2UnitySky.cs        (runs at play time)

    Returns ``(package_path, asset_count, missing_scripts)``.
    """
    builder = Builder()
    builder.add_tree(f"{ASSETS_ROOT}/{root}/{map_name}", out_dir)

    missing = []
    scripts_dir = _unity_scripts_dir()
    # Anything named *Importer.cs uses UnityEditor and must live in Editor/.
    # The runtime components must NOT, or they cannot run in play mode or in a
    # build. Every .cs found is shipped, so adding one needs no change here.
    found = sorted(f for f in os.listdir(scripts_dir)
                   if f.endswith(".cs")) if scripts_dir else []
    if not found:
        missing.append("unity/*.cs")
    for filename in found:
        editor_only = filename.lower().endswith("importer.cs")
        destination = f"{ASSETS_ROOT}/{root}/Editor" if editor_only else f"{ASSETS_ROOT}/{root}"
        builder.add_file(f"{destination}/{filename}",
                         os.path.join(scripts_dir, filename))

    builder.write(package_path)
    return package_path, len(builder), missing
