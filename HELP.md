# Help

**The game says that the service has ended.**
The patch is not active. Check the game version (01.15), the folder, and that the parts are switched on. If there is a folder named `user` beside shadPS4, use the `patches` folder in there.

**Crashes or strange faults after changing patches.**
Remove all other folders whose names begin with `HappyDungeons`, and never switch on "Play Offline" and "Play Online" together.

**It does not start, or crashes while loading, at a high resolution.**
Set Additional DMem Allocation in shadPS4's settings of the game to the number that the patch maker page shows. With the ready-made files, switch on "More graphics memory" and set it to 960. For 4K, or 3440 x 1440 with 3x, together with sharper 3D models in menus that is not enough: make your patch with the patch maker page. Or choose a smaller size.

**It is too slow.**
Lower `vblank_frequency`, go back to the original resolution, or try the lighter graphics.

**It still shows 30 fps.**
Switch on "Smooth FPS Patch" and set `vblank_frequency` above 60. A PS4 always shows 30.

## Online

**A network error when opening a lobby.**
shadPS4 signs in only when a game starts, and it does not try again. So the server has to be on first: start the game again.

If it stays, look at shadPS4's settings. It needs **both** addresses, Server (ends with `:31313`) and WebAPI Server (begins with `http://`, ends with `:31315`). With only the first one shadPS4 says "signed in", but the game stays offline. Check the name and password in the user manager too. Whoever runs the server sees there why you were refused.

**A network error when joining somebody's lobby.**
Start the game again first: shadPS4 signs in only when it starts. If it stays, ask whoever runs the server to update it and to look at what it writes when you join. It names the reason.

**You are always alone in your lobby.**
You and your friend need the same patch version and the same events. Both go back to the title screen once.

**"This player's profile couldn't be loaded" when adding a friend in a lobby.**
The server is too old: whoever runs it has to update it. You need no new patch.

**Others cannot reach you directly.**
Switch on "Enable UPNP" in shadPS4's network settings. Without a direct way the server passes everything on, which is slower.

**Two people play in one home.**
Give each PC a different P2P Port in shadPS4's network settings.

## Saves

**Where are they?**
Offline: on your device, in files that begin with `hds_`. shadPS4 keeps them in `user/download/CUSA09120`, a PS4 in `/data`. Online: on the server, with a copy on your device.

**My old save is not there online.**
Everybody begins with a new save on a server. Your offline save is unchanged and comes back with the offline patch.

**I played the Xbox version on PC (WinDurango).**
If your server also runs the PC version, sign in on its friends page with your account file and press "Keep my saves the same". Then you can play on the PC, go on here, and the other way round. Happy Jewels come along. For further players on your console, choose there who they are on the PC.

Close the game on one side before you start it on the other. Otherwise the one that saves last counts, and the server keeps the other save as a backup.

**Can I play in Japanese?**
Yes. Set the language of your PS4, or the console language in shadPS4, to Japanese and start the game again. All other languages give English.

**Do I lose my login streak when I miss a day?**
No. The game counts the days on which you come and goes on where you were. A new day begins at 7:00 UTC.

**I played while the server was off.**
Your progress is sent when the server is back. If you also played on another device, the newer save counts and the server keeps the other as a backup.

## Reporting a problem

Say whether you play on shadPS4 (which version) or a PS4, which parts are on, and what happened. **Never share** your account file, shadPS4's `users.json` or a PS4 online patch: they hold your sign-in.
