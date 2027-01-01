# Happy Dungeons online server

One server is enough for you and your friends. It signs players in and keeps their saves, Happy Jewels, friends and lobbies. The dungeon itself runs between the players, so a small computer will do.

## Start it

You need Python 3.9 or newer.

1. Copy `config.example.json` to `config.json`.
2. In this folder, run `python hd_online.py config.json`.

Leave the window open. Ctrl+C ends it. What it shows is also in `server.log`.

## Let others reach it

Open these ports in the firewall, and forward them in your router:

| Port | Kind | What for |
|---|---|---|
| 31500 | TCP and UDP | the game |
| 31313 | TCP | shadPS4 sign-in |
| 31315 | TCP | shadPS4: the way into the game, players' profiles, invitations. **Without it nobody on shadPS4 can play online**, although shadPS4 says "signed in" |
| 31314 | UDP | matchmaking of other games in shadPS4; Happy Dungeons does not need it |
| 31510 to 31573 | UDP | lobbies of three or four, when some cannot reach each other directly |

On a rented server the provider often has a firewall of its own: open the ports there too. If players get a network error when they join, look at what the server writes: it says who was refused and why, and names the port nothing came through.

### Check it from outside

On **another** computer, best at home, in this folder:

```
python check_ports.py play.example.com
```

It says which ports are open, for TCP and for UDP, and what to type when one is closed. It needs no login. Do this after every change of the firewall: with UDP closed players can sign in and see lobbies, but get a network error when they join.

With `ufw` the ports are opened like this (31500 without `/tcp` means both kinds):

```
sudo ufw allow 31500
sudo ufw allow 31313/tcp
sudo ufw allow 31315/tcp
sudo ufw allow 31314/udp
sudo ufw allow 31510:31573/udp
```

Players with a strict NAT (NAT type 3) need nothing of their own: the server passes their game on. That is what the UDP ports are for.

The friends page (port 31501) opens only on the server's own computer at first. **Put it behind HTTPS** before others use it, for example with Caddy: passwords cross it. shadPS4 sends its password without encryption, so tell players to use one they use nowhere else.

## How players join

1. **Get a login:** open the friends page (`http://127.0.0.1:31501` on the server), choose a name and a password, and press "I am new". For a PS4, also press "Get my account file".
2. **Make the patch:** open `patch-maker.html`, choose Online and follow its steps.

## Other games in shadPS4

shadPS4 uses one server for all its games. So this server also answers what other games ask of shadNet: friends and profiles, trophies, score boards, cloud storage, matchmaking, invitations and messages. Whether a certain game is content with it has not been tried.

Their data lie in `shadps4_games.db`. One player can fill at most about 64 MB there. Nothing is sold: games find an empty shop.

## Saves

They are in the folder `saves`, one file for each player. When two devices went on by themselves, the newer save counts and the other one is kept as `<player>.<time>.old.json`, the last ten of each player.

Players can go back to one of them themselves: "Earlier saves" on the friends page. It shows when each was played and how many missions it has cleared. The save they had becomes an earlier save too. With "Keep my saves the same", the PC gets the chosen save as well.

To put back a player's save from a daily backup: stop the server, take the player's file out of the ZIP and put it into `saves` as `<player>.1-0.old.json` (so `123_0.json` becomes `123_0.1-0.old.json`). Start the server, and the player finds it under "Earlier saves".

## Backups

Once a day the server puts its own files into `backups/<date>.zip`: logins and friends, Happy Jewels, saves, and what other games keep. It keeps the last seven. **Copy them to another computer now and then**: they lie on the same disk. They do not hold the files of the PC version's server.

To go back: stop the server, delete `shadps4_games.db-wal` and `shadps4_games.db-shm` if they are there, unpack the ZIP over the server's files and start it again.

## Keep players out

Write a file `banned.txt`, one player in a line: the online ID, the player's number or an IP address. `#` begins a remark. The server sees a change within seconds, and who is on it has to go at once.

Anybody can make a new login, so name the address too, or set `newLogins` to `false`. Several players can share one address.

## Something does not work for a player

They sign in on the friends page and press "Check my connection". It says when shadPS4 and the game last came, and what was refused and why, since the server was started. To read the server's own messages there as well, put your login name into `owners` in `config.json` and start the server again.

## A player forgot the password

Stop the server, then run this with the player's login name:

```
python hd_online.py config.json --new-password Name
```

It shows a new password. Make sure that it is really that player who asks. They can change it on the friends page. Players with a PS4 can also sign in there with their account file and choose a new password themselves.

## Events

Players get the event files in the folder `events` at the title screen. **They belong to the publisher and are not included.** The game runs without them.

For events between two dates, put them into folders of their own inside `events` and list them in `events/calendar.json`:

```json
[{"folder": "halloween", "from": "10-20", "to": "11-02"},
 {"folder": "launch party", "from": "2027-01-15 18:00", "to": "2027-01-17 23:59"}]
```

Times are in UTC. Without a year, an event comes back every year.

## Settings

All are optional.

| Setting | Usual value | Meaning |
|---|---|---|
| `listen`, `port` | `127.0.0.1`, 31500 | `0.0.0.0` lets others in |
| `publicAddress` | empty | the server's address on the internet (a number), when it is behind a router or in a cloud |
| `relayPorts` | `[31510, 31573]` | UDP ports for players without a direct path, when port 31500 alone is not enough |
| `webListen`, `webPort` | `127.0.0.1`, 31501 | friends page; 0 turns it off |
| `shadnetPort`, `shadnetWebPort` | 31313, 31315 | shadPS4 sign-in; 0 turns it off. Matchmaking of other games uses the UDP port after the first one |
| `newLogins` | `true` | `false`: no new players without an account file |
| `owners` | `[]` | login names, for example `["Anna"]`: these players see the server's newest messages on the friends page, under "Check my connection", without IP addresses |
| `freeJewels` | `false` | `true`: free Happy Jewels on the friends page |
| `logins`, `jewels` | `shadps4_logins.json`, `happy_jewels.json` | the server's own files |
| `shadnetData` | `shadps4_games.db` | what other games in shadPS4 keep |
| `titleFiles` | `title_files` | folder with files that other games load from their maker: `<communication ID>-<slot>.tss`. None are included |
| `scoreBoards` | `{}` | how a score board of another game counts, for example `{"NPWR00000_00/1": {"ascending": 1}}` when the lowest score is the best |
| `saves`, `events` | `saves`, `events` | folders for saves and events |
| `banned` | `banned.txt` | players and addresses that are kept out |
| `backups` | `backups` | folder for the daily backups; empty: none |
| `logFile` | `server.log` | what the window shows, at most about 10 MB. It holds players' names and addresses. Empty: none |
| `accounts`, `friends` | `accounts.json`, `friends.json` | players and friends of a HappyDungeons-PS4 server. These two files are only read |

**Never publish** `shadps4_logins.json`, `happy_jewels.json`, `shadps4_games.db`, `server.log` and the folders `saves` and `backups`.

## The PC version (Xbox build with WinDurango)

It needs another server: `experimentalserver.py` in [dependencies](../dependencies/HappyDungeons-PS4/README.md). Both can run side by side. To share accounts, let `accounts` and `friends` point to `_players.json` and `friends.json` in that server's `data` folder. The saves lie in the same folder. A player can switch on "Keep my saves the same" on the friends page, and then this server also **writes** that player's saves there, so it needs the right to do so. Who has done so is kept in `saves/links.json`. When both sides have changed, the newer save counts and the other one becomes a backup (`.old.json` in `saves`).

## For developers

[PROTOCOL.md](PROTOCOL.md) describes the messages. The server is based on [HappyDungeons-PS4](https://github.com/Takoroka/HappyDungeons-PS4) by Takoroka and contributors; both notices are in [LICENSE](LICENSE).
