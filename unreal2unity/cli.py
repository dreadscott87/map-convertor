"""Command-line interface: ``unreal2unity convert <map.t3d> -o <dir>``."""

from __future__ import annotations

import argparse
import sys

from . import __version__, convert, convert_file, t3d


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="unreal2unity",
        description="Convert an old Unreal Engine map (.unr package or .t3d text "
                    "export) into Unity-ready assets (scene.json + geometry.obj).",
    )
    parser.add_argument("--version", action="version", version=f"unreal2unity {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    c = sub.add_parser("convert", help="convert a .unr or .t3d map to Unity assets")
    c.add_argument("input", help="path to the .unr package or .t3d map export")
    c.add_argument("-o", "--out", default="out", help="output directory (default: ./out)")
    c.add_argument(
        "--uu-per-metre", type=float, default=convert.DEFAULT_UU_PER_METRE,
        help=f"Unreal units per metre for world scale (default: {convert.DEFAULT_UU_PER_METRE})",
    )
    c.add_argument(
        "--no-unitypackage", action="store_true",
        help="skip writing the .unitypackage (loose files only)",
    )
    c.add_argument(
        "--no-sounds", action="store_true",
        help="skip sound extraction",
    )
    c.add_argument(
        "--no-textures", action="store_true",
        help="skip texture extraction (mesh only, no UVs or materials)",
    )
    c.add_argument(
        "--textures-dir", action="append", default=[], metavar="DIR",
        help="extra folder to search for .utx texture packages (repeatable)",
    )

    args = parser.parse_args(argv)

    if args.command == "convert":
        try:
            scene = convert_file(args.input, args.out,
                                 uu_per_metre=args.uu_per_metre,
                                 with_textures=not args.no_textures,
                                 texture_dirs=args.textures_dir,
                                 unity_package=not args.no_unitypackage,
                                 with_sounds=not args.no_sounds)
        except FileNotFoundError:
            print(f"error: no such file: {args.input}", file=sys.stderr)
            return 2
        except t3d.MapFormatError as exc:
            print(f"error: cannot read {args.input}: {exc}", file=sys.stderr)
            return 2
        counts = scene["meta"]["counts"]
        title = scene["meta"]["title"] or "(untitled)"
        print(f"Converted {title!r} -> {args.out}/")
        print(f"  brushes:        {counts['brushes']}")
        print(f"  lights:         {counts['lights']}")
        print(f"  player starts:  {counts['player_starts']}")
        print(f"  teleporters:    {counts['teleporters']}")
        print(f"  pickups:        {counts['pickups']}")
        if counts.get("decorations"):
            print(f"  decorations:    {counts['decorations']} "
                  f"({counts.get('decoration_meshes', 0)} meshes)")
        if counts.get("movers"):
            print(f"  movers:         {counts['movers']}")
        if counts.get("sky_brushes"):
            n = len(scene.get("sky") or [])
            print(f"  sky:            {counts['sky_brushes']} brushes in "
                  f"{n} zone(s), split into its own mesh")
        if counts.get("textures"):
            approx = len(scene["meta"].get("textures_approximated") or [])
            extra = f" ({approx} simulated)" if approx else ""
            print(f"  textures:       {counts['textures']}{extra}")
        if counts.get("sounds"):
            print(f"  sounds:         {counts['sounds']}")
        if counts.get("animated_textures"):
            print(f"  animated:       {counts['animated_textures']}")
        missing = scene["meta"].get("textures_missing") or {}
        if missing:
            total = sum(len(v) for v in missing.values())
            detail = ", ".join(f"{k} ({len(v)})" for k, v in list(missing.items())[:4])
            print(f"  not found:      {total} texture(s) from {detail}")
        if scene.get("unity_package"):
            print(f"  unity package:  {scene['unity_package']} "
                  f"({counts.get('package_assets', 0)} assets)")
        written = "scene.json, geometry.obj"
        for entry in (scene.get("sky") or []):
            written += f", {entry['mesh']}"
        if counts.get("textures"):
            written += ", geometry.mtl, textures/"
        if counts.get("sounds"):
            written += ", sounds/"
        if scene.get("unity_package"):
            written += f", {scene['unity_package']}"
        print(f"  wrote:          {written} in {args.out}/")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
