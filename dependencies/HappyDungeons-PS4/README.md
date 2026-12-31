# HappyDungeons-PS4 by Takoroka and contributors

From <https://github.com/Takoroka/HappyDungeons-PS4>, MIT license. [LICENSE](LICENSE) in this folder is that project's own notice, unchanged. It covers everything in this folder.

| Here | There | Changed by us? |
|---|---|---|
| `dungeons-server/` | the same | no. The Happy Dungeons server and players' website that our online play started from |
| `server/` | the same | no. Its gateway for the PS4, for version 01.11 |
| `frame_code_builder.py` | `tools/make_fps_patch.py` | yes. Puts machine code together; our patches are made with it |
| `local_save_builder_v111.py` | `tools/make_localsave_patch.py` | yes. Keeps saves in files; its machine code is part of the offline and online patches |

**To play you need nothing from here.** The server for version 01.15 is in [server](../../server/README.md).

Parts of this work are also in `server/`, in `patch-maker.html`, and in the patches in `shadps4/` and `ps4/`. The same notice applies to those parts.
