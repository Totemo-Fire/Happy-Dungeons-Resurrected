# Changes

## Since the first version

- **Launcher for Windows**: one window, one Play button. Logins, up to four players on one PC, resolution and frame rate, and it can be added to Steam. A special version plays on Takoroka's server
- Launcher: its texts and groups are now those of the patch maker page
- Launcher: **Controls and settings** opens shadPS4's own launcher, recommended if you need to set up controllers
- Launcher: after a crash it offers a report to send, without your name or password
- Launcher: a game whose update is in a separate folder (`CUSA09120-UPDATE`) now starts with that update
- Fix: the game no longer crashes when you choose something that costs nothing in the Item Shop, Recycle Shop, Madness Shop or Treasure House. Everybody who plays on a server with free goods needs this fix
- Patch maker page: it works out the extra graphics memory for every resolution and for sharper 3D models, and shows the number for Additional DMem Allocation. Sizes above 1280 x 720 now need that setting
- Fix: the extra graphics memory for 4K was too small, which could crash the game while it loads. In the ready-made files "More graphics memory" is now 960 MB instead of 512: **set Additional DMem Allocation to 960 as well**, otherwise the game does not start
- Online play: every CPU now calculates exactly the same dungeon. Before, players with CPUs of different makers could be disconnected after a few steps. **Everybody needs the new online patch**: players with the old one and the new one do not find each other's lobbies
- Online server: two players who cannot reach each other directly now need only port 31500. Before, they got a network error when the ports 31510 to 31573 were closed. The server also writes why somebody could not join or sign in. Players need no new patch for this
- Online server: sending a friend request to another player in a lobby works. Before, shadPS4 said "This player's profile couldn't be loaded"
- Online server: shadPS4's "Enable UPNP" now works with it, so more players reach each other directly
- Online server: "Keep my saves the same" with the save from PC now really brings that save to PS4 and shadPS4. Before, a newer save on shadPS4 could win and replace the one on PC too. The page also says when your game has not loaded it yet
- Online server: **Earlier saves** on the friends page: go back to a save the server has kept, for example after choosing the wrong one
- Online server: **Check my connection** on the friends page says what went wrong: a wrong password, an old patch, a game that did not come online, a player who could not be reached. The server's owner can read its messages there too (`owners` in the settings)
- Online server: `check_ports.py` tells from any other computer whether the server's ports are open, UDP too. The server itself now notices when a game's UDP does not arrive, and says so before a lobby fails
- Online server: the friends page gives shadPS4 players a login file, for programs that put the login into shadPS4, such as a launcher
- Online server: it makes a backup every day, keeps what it writes in `server.log`, and can keep players out (`banned.txt`)
- Online server: players who blocked each other on the friends page do not find each other's lobbies any more. An invitation or a lobby code still works
- Online server: a new password or a new account file signs out everybody who uses the old one. A player who forgot the password can get a new one from the server's owner
- Online server: nobody can lock a player out any more by trying wrong passwords, and broken messages can no longer fill its memory
- Online server: it also answers what other games in shadPS4 ask of shadNet: profiles, trophies, score boards, cloud storage, matchmaking and messages
- Online server: players who also play the Xbox version on PC (WinDurango) can keep their saves the same on both sides. They switch it on on the friends page
- The high FPS patch is now called Smooth FPS. Its folder was `HappyDungeonsInBetween115` and is now `HappyDungeonsSmoothFPS115`: **remove the old folder** before you copy the new one
- Patch maker page: an online patch for shadPS4 now comes in the folder `HappyDungeonsOnline115`. If you have an online patch in `HappyDungeonsOffline115`, remove that folder

## First version

- Play offline, on shadPS4 and PS4
- Play online with up to four players, on your own server
- Saves, Happy Jewels, shops and events from the server
- Up to 144 fps, in shadPS4
- Resolutions up to 4K and wide screens, in shadPS4
- Lighter graphics for weaker graphics cards, in shadPS4
- Fix: the fire of the Goblin Mage's bombs stays on their fuses
- Patch maker page
