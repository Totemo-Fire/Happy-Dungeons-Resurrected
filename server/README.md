# Happy Dungeons online server

One server is enough for you and your friends. It signs players in and keeps their saves, Happy Jewels, friends and lobbies. The dungeon itself runs between the players, so a small computer will do.

## Start it

You need Python 3.9 or newer.

1. Copy `config.example.json` to `config.json`.
2. In this folder, run `python hd_online.py config.json`.

Leave the window open. Ctrl+C ends it.

## Let others reach it

Open these ports in the firewall, and forward them in your router:

| Port | Kind | What for |
|---|---|---|
| 31500 | TCP and UDP | the game |
| 31313 | TCP | shadPS4 sign-in |
| 31315 | TCP | shadPS4 invitations |
| 31510 to 31573 | UDP | players who cannot reach each other directly |

The friends page (port 31501) opens only on the server's own computer at first. **Put it behind HTTPS** before others use it, for example with Caddy: passwords cross it. shadPS4 sends its password without encryption, so tell players to use one they use nowhere else.

## How players join

1. **Get a login:** open the friends page (`http://127.0.0.1:31501` on the server), choose a name and a password, and press "I am new". For a PS4, also press "Get my account file".
2. **Make the patch:** open `patch-maker.html`, choose Online and follow its steps.

## Saves

They are in the folder `saves`, one file for each player. When two devices went on by themselves, the newer save counts and the other stays as `<player>.<time>.old.json`, the last five of each player.

To put one back: stop the server, keep a copy of the player's file, rename the old one to its name, and set `rev` in it higher than in the file you replaced.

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
| `relayPorts` | `[31510, 31573]` | one for each pair of players that needs it |
| `webListen`, `webPort` | `127.0.0.1`, 31501 | friends page; 0 turns it off |
| `shadnetPort`, `shadnetWebPort` | 31313, 31315 | shadPS4 sign-in; 0 turns it off |
| `newLogins` | `true` | `false`: no new players without an account file |
| `freeJewels` | `false` | `true`: free Happy Jewels on the friends page |
| `logins`, `jewels` | `shadps4_logins.json`, `happy_jewels.json` | the server's own files |
| `saves`, `events` | `saves`, `events` | folders for saves and events |
| `accounts`, `friends` | `accounts.json`, `friends.json` | players and friends of a HappyDungeons-PS4 server. These two files are only read |

**Back up** `shadps4_logins.json`, `happy_jewels.json` and the folder `saves`, and never publish them.

## The PC version (Xbox build with WinDurango)

It needs another server: `experimentalserver.py` in [dependencies](../dependencies/HappyDungeons-PS4/README.md). Both can run side by side. To share accounts, let `accounts` and `friends` point to `_players.json` and `friends.json` in that server's `data` folder. The saves lie in the same folder. A player can switch on "Keep my saves the same" on the friends page, and then this server also **writes** that player's saves there, so it needs the right to do so. Who has done so is kept in `saves/links.json`. When both sides have changed, the newer save counts and the other one becomes a backup (`.old.json` in `saves`).

## For developers

[PROTOCOL.md](PROTOCOL.md) describes the messages. The server is based on [HappyDungeons-PS4](https://github.com/Takoroka/HappyDungeons-PS4) by Takoroka and contributors; both notices are in [LICENSE](LICENSE).
