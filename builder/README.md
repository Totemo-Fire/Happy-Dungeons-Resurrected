# Make the patches with Python

This does the same as `patch-maker.html` for offline and online play, and holds the source of both patches.

You need Python 3.9 or newer and the decrypted `eboot.bin` of your own copy of the game, version 01.15. It is only read.

| Patch | Command |
|---|---|
| shadPS4, offline | `python build_patches.py <eboot.bin>` |
| shadPS4, online | `python build_patches.py <eboot.bin> --online` |
| PS4, offline | `python build_patches.py <eboot.bin> --ps4` |
| PS4, online | `python build_patches.py <eboot.bin> --ps4 --online=play.example.com:31500 --account=<account file>` |

The result is in the folder `made`, or in the one you name with `--out=<folder>`. The other shadPS4 patches are ready-made in `../shadps4`.

- The account file comes from the server's friends page. **Do not share it or the PS4 online patch:** both hold your sign-in.
- `--offline-lobby` (online only) opens a lobby for you alone when the server is out of reach.

## Changing something

- `build_patches.py`: the changes to the game, with the reason for each
- `online_edition.py`: what online play adds
- `parts/`: the parts written in C; `compiled.json` holds them compiled. After a change, add `--compile=<bin folder of LLVM>` once for each command above
- `one_entry_per_patch.py`: names and descriptions
