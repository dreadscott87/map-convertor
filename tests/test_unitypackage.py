"""Tests for the ``.unitypackage`` writer.

A ``.unitypackage`` is a gzipped tar of ``<guid>/{asset,asset.meta,pathname}``
triples. These check the archive is well formed, since a malformed one fails
silently inside Unity rather than raising anything here.

Run with: ``python -m pytest`` (or ``python tests/test_unitypackage.py``).
"""

import os
import shutil
import sys
import tarfile
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unreal2unity import unitypackage  # noqa: E402


def _read(path):
    """Return ``{guid: {member: bytes}}`` for a written package."""
    out = {}
    with tarfile.open(path, "r:gz") as tar:
        for member in tar.getmembers():
            guid, _, name = member.name.partition("/")
            out.setdefault(guid, {})[name] = tar.extractfile(member).read()
    return out


def _paths(entries):
    return {v["pathname"].decode() for v in entries.values()}


def _tmp_package(builder):
    fd, path = tempfile.mkstemp(suffix=".unitypackage")
    os.close(fd)
    builder.write(path)
    return path


def test_every_entry_has_pathname_and_meta():
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/bar.txt", b"hello")
    path = _tmp_package(b)
    try:
        entries = _read(path)
        for guid, members in entries.items():
            assert "pathname" in members, guid
            assert "asset.meta" in members, guid
    finally:
        os.unlink(path)


def test_meta_guid_matches_directory_name():
    """Unity keys the asset off the meta's guid; a mismatch imports nothing."""
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/bar.txt", b"hello")
    b.add_bytes("Assets/Foo/baz.txt", b"world")
    path = _tmp_package(b)
    try:
        for guid, members in _read(path).items():
            meta = members["asset.meta"].decode()
            assert f"guid: {guid}" in meta
            assert "fileFormatVersion: 2" in meta
    finally:
        os.unlink(path)


def test_folders_are_declared_but_carry_no_asset():
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/Bar/baz.txt", b"x")
    path = _tmp_package(b)
    try:
        entries = _read(path)
        by_path = {v["pathname"].decode(): v for v in entries.values()}
        assert "asset" not in by_path["Assets/Foo"]
        assert b"folderAsset: yes" in by_path["Assets/Foo"]["asset.meta"]
        assert "asset" in by_path["Assets/Foo/Bar/baz.txt"]
        assert b"folderAsset" not in by_path["Assets/Foo/Bar/baz.txt"]["asset.meta"]
    finally:
        os.unlink(path)


def test_assets_root_is_not_shipped_as_a_folder():
    """Unity owns Assets/ and it has no .meta; shipping one confuses the import."""
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/bar.txt", b"x")
    path = _tmp_package(b)
    try:
        assert "Assets" not in _paths(_read(path))
    finally:
        os.unlink(path)


def test_asset_bytes_survive_the_round_trip():
    payload = bytes(range(256)) * 8
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/blob.bin", payload)
    path = _tmp_package(b)
    try:
        entries = _read(path)
        blob = next(v for v in entries.values()
                    if v["pathname"].decode().endswith("blob.bin"))
        assert blob["asset"] == payload
    finally:
        os.unlink(path)


def test_guids_are_stable_across_builds():
    """Re-importing an updated map should overwrite, not duplicate."""
    assert unitypackage.guid_for("Assets/A/b.obj") == unitypackage.guid_for("Assets/A/b.obj")
    assert unitypackage.guid_for("Assets/A/b.obj") != unitypackage.guid_for("Assets/A/c.obj")
    assert len(unitypackage.guid_for("Assets/A/b.obj")) == 32


def test_add_tree_preserves_structure_and_skips_dotfiles():
    src = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(src, "textures"))
        open(os.path.join(src, "geometry.obj"), "w").write("o x")
        open(os.path.join(src, "textures", "wall.png"), "wb").write(b"\x89PNG")
        open(os.path.join(src, ".DS_Store"), "wb").write(b"junk")
        b = unitypackage.Builder()
        b.add_tree("Assets/Unreal2Unity/Map", src)
        path = _tmp_package(b)
        try:
            paths = _paths(_read(path))
            assert "Assets/Unreal2Unity/Map/geometry.obj" in paths
            assert "Assets/Unreal2Unity/Map/textures/wall.png" in paths
            assert "Assets/Unreal2Unity/Map/textures" in paths
            assert not any(p.endswith(".DS_Store") for p in paths)
        finally:
            os.unlink(path)
    finally:
        shutil.rmtree(src)


def test_build_for_output_places_the_unity_scripts():
    """The importer is Editor-only; the sky component must not be in Editor/."""
    src = tempfile.mkdtemp()
    out = tempfile.mkdtemp()
    try:
        open(os.path.join(src, "geometry.obj"), "w").write("o x")
        pkg = os.path.join(out, "Map.unitypackage")
        _, count, missing = unitypackage.build_for_output(src, "Map", pkg)
        assert count >= 1
        paths = _paths(_read(pkg))
        assert "Assets/Unreal2Unity/Map/geometry.obj" in paths
        if "Unreal2UnityImporter.cs" not in missing:
            assert "Assets/Unreal2Unity/Editor/Unreal2UnityImporter.cs" in paths
        if "Unreal2UnitySky.cs" not in missing:
            assert "Assets/Unreal2Unity/Unreal2UnitySky.cs" in paths
            assert "Assets/Unreal2Unity/Editor/Unreal2UnitySky.cs" not in paths
    finally:
        shutil.rmtree(src)
        shutil.rmtree(out)


def test_map_names_are_made_safe_for_unity_asset_paths():
    """UT map names contain characters Unity rejects in an asset path."""
    import unreal2unity
    assert unreal2unity._safe_name("CTF-Face]III[") == "CTF-Face_III"
    assert unreal2unity._safe_name("DM-Crono") == "DM-Crono"
    assert unreal2unity._safe_name("my map (v2)") == "my_map__v2"
    assert unreal2unity._safe_name("???") == "UnrealMap"


def test_package_is_a_gzipped_tar():
    b = unitypackage.Builder()
    b.add_bytes("Assets/Foo/bar.txt", b"x")
    path = _tmp_package(b)
    try:
        with open(path, "rb") as fh:
            assert fh.read(2) == b"\x1f\x8b", "not gzip-compressed"
        assert tarfile.is_tarfile(path)
    finally:
        os.unlink(path)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")
