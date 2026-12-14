"""Assemble the Windows source distribution on any platform."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
output = root / "dist" / "Unreal2Unity-Windows.zip"
output.parent.mkdir(exist_ok=True)
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for pattern in ("Run Unreal2Unity.cmd", "Build Windows.cmd", "LICENSE",
                    "README.md", "packaging/launcher.py", "unity/*.cs",
                    "unreal2unity/*.py"):
        for path in sorted(root.glob(pattern)):
            data = path.read_bytes()
            if path.suffix == ".cmd":
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            archive.writestr(path.relative_to(root).as_posix(), data)
print(output)
