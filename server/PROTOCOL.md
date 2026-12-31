# Happy Dungeons online protocol (version 4)

Between `online_lobby_client.c` (inside the game) and `hd_online.py`. All numbers little-endian unless noted.

## Finding the server by its name

On the same port, before anything else: `GET /hd/find HTTP/1.1` and its headers. Answer: page 200 with one line, `HD1 <a.b.c.d> <port>`, then the connection
ends. The game then connects to that number (TCP and UDP). Any other web request ends the connection without an answer. A patch with a number does not ask.

## shadPS4's own login

shadPS4 signs in to `shadnet.py` by itself (port 31313, shadNet's protocol). Its game has no key in the patch and asks for one through the emulator, before every connection:
`GET /v1/users/me/happydungeons/key` on port 31315, with the token of that sign-in. Answer: `HD1 <a.b.c.d> <port> <64 hex digits>`: where the server is, and 32 bytes that stand in for the
account's key once, within 60 seconds. xuidBase is the number the server gave shadPS4 as the account ID. From HELLO on nothing differs from a PS4.

## TCP frames

`u32 size` (whole frame, 12 to 16384), `u16 type`, `u16 0`, `u32 request`, then the body.

| Type | From | Body |
|---|---|---|
| 1 HELLO | game | `u32 protocol, u32 patch version, u64 xuidBase, 16 bytes nonce C` |
| 2 CHALLENGE | server | `16 bytes nonce S` |
| 3 PROOF | game | `SHA-256(key "client" C S xuidBase version)`, own name (16 bytes), home network address (4 bytes) |
| 4 WELCOME | server | `SHA-256(key "server" C S xuidBase version)`, 16-byte UDP token |
| 5 REFUSED | server | `u32` 1 other version, 2 account not known or wrong key |
| 6 REQUEST | game | `u16 operation, u16 context` and its fields (`Server.search` ... in hd_online.py read them in order). Context 1 to 8: which player at this console asks. Opening and joining begin with who that is: `u32 user` (0 = the account's own player), 16 bytes name |
| 7 REPLY | server | `u16 operation, u16 shape, u32 error`, then the block |
| 8 ROOM_EVENT | server | `u64 room, u16 event, u16 shape, u16 context, u16 0`, then the block. Every member hears it, so a console with two players gets it twice |
| 9 PEER | server | `u64 room, u16 console, u16 count, 8 bytes token`, count (at most 3) x (`4 bytes address, u16 port` both network order, `u16 0`) |
| 10 PROBE_OK | game | `u64 room, u16 console, 4 bytes address, 2 bytes port` (network order): the other player answered from there |
| 11 PATH | server | `u64 room, u16 console, u16 status` (0 none or over, 1 say hello to the relay, 2 connected), address and port as in PEER; 0.0.0.0 = the server |
| 12 PING, 13 PONG | game, server | empty |
| 14 INVITE | server | `u64 room, 16 bytes name`: the player pressed Join on the web page |
| 15 CODE | server | `u64 room, 8 bytes` lobby code, zero-padded |
| 16 JEWELS | game | `u32 player` (0 the account's own, else the console user number), `u32 amount, u64 number`: spend this many. Amount 0 asks for the balance; with a number it first takes that spend back |
| 17 JEWELS_ARE | server | `u32` 0 done, 1 not enough, 2 not possible now, `u32` balance; `request` as in the question |
| 18 LINK | server | `u64 room, u16 context, u16 member, u16 console, u16 up`: this player of yours reaches that member, who sits at that console (after its PATH). The game hears this one. Players at one console get none about each other |
| 19 SAVES_ASK | game | `u32 guest` (0 the account's own player, else the console user number): how does this player's save stand? |
| 20 SAVE_GET | game | `u32 guest, u32 place` (1 to 5) |
| 21 SAVE_PUT | game | `u32 guest, u32 place, u32 at`, at most 8192 bytes. In order, from 0. No answer |
| 22 SAVE_COMMIT | game | `u32 guest, u32 rev, u32 age` (seconds since it was saved, by the device's own clock)`, u32 mask` (which places)`, u32 size[5]`: what was sent before is one save |
| 23 EVENTS_ASK | game | empty: which event files are on now? |
| 24 EVENT_GET | game | `u32 place` (0 to 43)`, 8 bytes` mark of the file as EVENTS_ASK told it |
| 25 DATA | server | answers 19, 20, 22, 23 and 24 with their `request`, in pieces: `u32 total, u32 at, bytes`. Total 0 = not to be had |

A spend counts only when the server has written it to its file. The game's jewel manager tries again when it gets no
answer, so every spend has a number of its own and an unanswered one is taken back before the next question.

## Saves and event files

- SAVES_ASK is answered with `u32 server, u32 rev, u32 size[5], u32 crc32[5]`. `server` is this server's own number (devices keep the saves of different servers apart by it), `rev` counts the changes; 0 = no save here.
- SAVE_COMMIT is answered with `u32 answer, u32 rev`: 0 taken, 1 the server's save is newer (what came is kept as a backup), 2 send all five places, 3 not possible now. The change is on the disk before the answer.
  `rev` in the question is the one the device had last. If it is the server's, the places in `mask` are taken. Otherwise another device has played: the newer one counts, by age. A device with rev 0 never replaces a save.
- EVENTS_ASK is answered with `u32 server`, then 44 x (`u32 size`, first 8 bytes of the file's SHA-256), in the game's own order of names (`events.py`). Size 0 = not on now.
- A game asks for saves with 19, sends what it has not sent yet, and fetches with 20 only the places that differ. For events it fetches with 24 only what it has not kept.

`key = SHA-256("HDPS4 online key v1\0" xuidBase "." secret)`; in the proofs xuidBase and the version are u64.
The key and the secret never cross the network. The connection itself is not encrypted: someone who controls the
network between the game and the server can read and change lobby traffic, but cannot sign in as the player later.

## Blocks

`layouts.py`: Matching2 reply structures with offsets where the pointers go. Rule for the sender: objects lie in the
block in the order the reader visits them (each structure, then its fields in order, a list's next element last).
The client accepts an object only if it starts at or after the end of the previous one, so objects can never overlap
or be used twice.

## UDP

From the game's own P2P port (3658, virtual port 29001), after the PS4's P2P header (`ff 83`, or `ff a3` with a 4-byte
communication ID, and the two virtual ports). Body: `"HDOU"` and
- `1`, 16-byte UDP token: hello, to the server port (and to the relay port of a pair);
- `2`, 4 bytes address, `u16` port (network order): the server's answer, with the place it saw the hello come from. The game needs its own address as others see it;
- `3`, 8-byte pair token, `u8` 0 question / 1 answer: between two games.
