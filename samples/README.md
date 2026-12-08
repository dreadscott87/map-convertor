# Sample maps

Map files are **not** committed to this repo — original Unreal levels
(`.unr`, `.ut2`, `.t3d`) are copyrighted by their authors. Bring your own.

## How to get a `.t3d` from an Unreal map

`unreal2unity` reads the **text export** of a level (`.t3d`), not the binary
package. Producing one is a one-time step in the original editor:

- **UnrealEd (UT99 / UT2004):** open the map, then
  `File → Export → Unreal Text (*.t3d)`, or on the console:
  `EXPORT LEVEL TEXT FILE=MyLevel.t3d`.
- **Community tools:** UT package extractors / `umodel` can also emit brush and
  actor text.

Then:

```bash
unreal2unity convert MyLevel.t3d -o out/
```

## Reference map

This converter was built and validated against **CTF-Face ("Facing Worlds")**
by Cedric 'Inoxx' Fiorentino — a classic Unreal Tournament capture-the-flag
map. Drop its `.t3d` here as `samples/ctfface.t3d` to reproduce the numbers in
the top-level README.
