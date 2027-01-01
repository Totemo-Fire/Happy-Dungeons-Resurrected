# Happy Dungeons Resurrected

Fan-made patches that bring Happy Dungeons (PS4, CUSA09120, version **01.15**) back after its servers closed. Play alone, or online with friends on your own server.

- **shadPS4** 0.22.0 or newer, or a **PS4** with GoldHEN
- You need your own copy of the game, updated to 01.15. **There are no game files here.**

## Windows: the launcher

The easiest way. It finds the game and shadPS4, makes the patch, sets up everything and starts the game. Nothing has to be installed.

1. Download it from [Releases](https://github.com/Totemo-Fire/Happy-Dungeons-Resurrected/releases). There is one for everybody, and one for Takoroka's server.
2. Unpack it, open it, press Play. The [launcher guide](LAUNCHER.md) has the details.

## Linux, macOS, PS4, or without the launcher

1. Download this repository (Code, Download ZIP) and unpack it.
2. Open `patch-maker.html` in your browser.
3. Choose what you want. The page makes your patch and shows how to install it.

To play online, you or a friend also needs to [run a server](server/README.md).

## Patches

| Patch | What it does | For |
|---|---|---|
| Play Offline | Play alone, with your saves on your device | shadPS4, PS4 |
| Play Online | Up to 4 players. The server keeps saves and Happy Jewels, and sends events | shadPS4, PS4 |
| Game fixes | Fixes faults of the original game, and crashes in shadPS4 | shadPS4, PS4 |
| Smooth FPS | Up to 144 fps, at the game's normal speed | shadPS4 |
| Resolution | From 960 x 540 to 4K, and wide screens | shadPS4 |
| Lighter graphics | Turns off costly effects for weaker graphics cards | shadPS4 |

## Install without the page

**shadPS4:** copy the folders you want from `shadps4/` into the `patches` folder of shadPS4, then switch the parts on or off under Cheats / Patches.

- Windows: `%APPDATA%\shadPS4\patches`
- Linux: `~/.local/share/shadPS4/patches`
- macOS: `~/Library/Application Support/shadPS4/patches`

Use either `HappyDungeonsOffline115` or `HappyDungeonsOnline115`, never both. "Play Online" is off until you switch it on.

For Smooth FPS, set `vblank_frequency` to twice the frame rate you want: 120 gives 60 fps.

**PS4, offline:** copy `ps4/CUSA09120.xml` to `/data/GoldHEN/patches/xml/` and switch the parts on in GoldHEN's game patch menu.

**PS4, online:** use the page. Your patch holds the key of your own account.

You can also make the patches with [Python](builder/README.md).

## More

- [Launcher guide](LAUNCHER.md)
- [Help](HELP.md)
- [Changes](CHANGELOG.md)
- [Credits](CREDITS.md)

Shops, Happy Cards and events use files that belong to the publisher. They are not included; please do not ask for them.

## License

Our work is under the [MIT license](LICENSE). The server is based on [HappyDungeons-PS4](dependencies/HappyDungeons-PS4/README.md) by Takoroka and contributors, also MIT. This is a fan project, not connected with Sony or with the makers or publisher of the game. Happy Dungeons belongs to its owners.
