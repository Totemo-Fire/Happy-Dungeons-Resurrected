"""Happy Dungeons online server for the PS4 build v1.15 (real PS4 and shadPS4), Python standard library only.

  py -3 hd_online.py [config.json]          settings and their defaults: DEFAULTS below

What it does: signs players in with their Happy Dungeons account, keeps the lobbies (the game's own Matching2 rooms),
tells players about each other, finds a direct path between every two players in a lobby and relays their traffic when
there is none. The game itself then plays peer to peer (input lockstep); nothing of the game runs here.

Accounts are the ones of the Happy Dungeons website (experimentalserver.py): its player list data/_players.json is
read (never written), {xuidBase: {"gamertag", "secret"}}. A patch does not carry the secret but a key made from it:
    key = SHA-256("HDPS4 online key v1\0" + xuidBase + "." + secret)
A player of shadPS4 needs no patch of their own: the emulator signs in (shadnet.py) and gets the game a key that works once.
Either way the key itself is never sent on this connection: both sides prove that they know it (HELLO / CHALLENGE / PROOF / WELCOME), because
the game's connection is not encrypted. PROTOCOL.md describes every message.

Everything from the network is untrusted: every length is checked, every list is capped, a player only ever acts as the
member they are, and a broken message ends that connection only.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import signal
import socket
import struct
import sys
import time

import events
import jewels
import layouts
import saves
import shadnet
import sync_with_windurango
import upkeep
import web

DEFAULTS = {
    "listen": "127.0.0.1", "port": 31500,         # TCP and UDP, same number
    "publicAddress": "",                          # number that games are sent to when they ask by the server's name; "" = the one they reached.
                                                  # Needed when this machine has a private address (router or cloud network in front)
    "relayPorts": [31510, 31573],                 # UDP, for a player who needs the relay to more than one other; the first goes over `port` itself
    "accounts": "accounts.json",                  # the website's data/_players.json
    "friends": "friends.json",                    # the website's data/friends.json
    "jewels": "happy_jewels.json",                      # Happy Jewels of every player; this server's own file, back it up
    "saves": "saves",                             # folder with every player's save; this server's own files, back them up
    "events": "events",                           # folder with the event files and their calendar (events.py)
    "freeJewels": False,                          # True: players can take Happy Jewel packs on the friends page as they like
    "webListen": "127.0.0.1", "webPort": 31501,   # the friends page; 0 = none
    "shadnetPort": 31313, "shadnetWebPort": 31315,      # shadPS4 signs in here with its own login (shadnet.py), TCP; 0 = no. Both have to be open, or
                                                  # shadPS4 is signed in and the game is not. Other games also need the UDP port after the first one
    "logins": "shadps4_logins.json",              # shadPS4 logins and friends; this server's own file, back it up
    "shadnetData": "shadps4_games.db",            # scores, trophies and cloud storage of shadPS4's other games; this server's own file, back it up
    "titleFiles": "title_files",                  # folder with files that other games load from their maker, <communication id>-<slot>.tss; yours to fill
    "scoreBoards": {},                            # how a board counts, "NPWR00000_00/<board>": {"ranks", "force", "ascending", "data_ranks", "data_size"}, all whole numbers
    "banned": "banned.txt",                       # players and addresses this server does not let in (upkeep.py); you write it
    "backups": "backups",                         # folder with a backup of the server's own files for each of the last seven days; "" = none
    "owners": [],                                 # login names, ["Anna"]: on the friends page these players see what the log says, without IP addresses
    "logFile": "server.log",                      # what the window shows, also in a file; "" = none. It holds players' names and addresses
    "newLogins": True,                            # anybody can make a login on the friends page; False: only who has an account file
    "directSeconds": 3.0, "relaySeconds": 6.0,    # how long to look for a direct path; then for the relay
    "maxConnections": 400, "maxPerAddress": 16,
    "forceRelay": False,                          # True: everybody goes over this server from the start; for a pair whose direct path fails again and again
}
PROTOCOL = 4                                      # 2: several players at one console, 3: three places in PEER, 4: saves and event files, all 31 December 2026
MAX_FRAME = 16384
MAX_ATTRS = 8
MAX_ATTR_SIZE = 45      # the game sends one attribute, 0x57 (45 bytes), and copies it into 48 bytes of stack (0x8cc4f0)
MAX_SEARCH = 20
HEAD = struct.Struct("<IHHI")                     # whole size, type, 0, request id
(HELLO, CHALLENGE, PROOF, WELCOME, REFUSED, REQUEST, REPLY, ROOM_EVENT, PEER, PROBE_OK, PATH, PING, PONG,
 INVITE, CODE, JEWELS, JEWELS_ARE, LINK, SAVES_ASK, SAVE_GET, SAVE_PUT, SAVE_COMMIT, EVENTS_ASK, EVENT_GET, DATA) = range(1, 26)
PIECE = 8192                                      # bytes of a save or an event file in one message
MAX_CONTEXT = 8                                   # each player at a console has a number there, 1 to 8 (offline_matching_server.c)
WAIT_FOR_UDP = 12                                 # seconds after signing in; the game says hello once a second until it is answered
UDP_MAGIC = b"HDOU"
U_HELLO, U_ACK, U_PROBE, U_TEST = 1, 2, 3, 4
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I

# requests, numbered by the event of their reply
SEARCH, CREATE, JOIN, LEAVE = 0x7106, 0x7101, 0x7102, 0x0103
EXT_LIST, SET_EXTERNAL, SET_INTERNAL, GET_INTERNAL = 0x7005, 0x0004, 0x0109, 0x010A
# room events
MEMBER_JOINED, MEMBER_LEFT, KICKED, DESTROYED = 0x8101, 0x8102, 0x1103, 0x1104
OWNER_CHANGED, ROOM_DATA = 0x1105, 0x1106
CAUSE_LEAVE, CAUSE_KICK, CAUSE_GONE, CAUSE_SERVER = 1, 2, 5, 4
# errors
E_BAD, E_FORBIDDEN, E_NO_ROOM = 0x80550D01, 0x80550D07, 0x80550D13
E_PASSWORD, E_FULL = 0x80550D17, 0x80550D19
WHY = {E_BAD: "broken request", E_FORBIDDEN: "not allowed", E_NO_ROOM: "there is no such lobby any more, or it is of another version of the patch",
       E_PASSWORD: "wrong password", E_FULL: "the lobby is full"}
WORDS = {SEARCH: "search", CREATE: "open a lobby", JOIN: "join", LEAVE: "leave", EXT_LIST: "ask for lobbies", SET_EXTERNAL: "change the lobby",
         SET_INTERNAL: "change the lobby", GET_INTERNAL: "ask for the lobby"}
# room flags
F_AUTO_GRANT, F_CLOSED, F_FULL, F_HIDDEN = 0x80000000, 0x40000000, 0x20000000, 0x10000000
DATA_HASH = 0x4E                                  # searchable number: hash of the delivered event data
# why a sign-in was refused
R_VERSION, R_ACCOUNT, R_BUSY = 1, 2, 3


class Bad(Exception):
    """A message that is not right: the connection ends."""


class Refuse(Exception):
    """A request that cannot be done: the game gets this error code."""

    def __init__(self, code, why=""):
        super().__init__(hex(code))
        self.code, self.why = code, why or WHY.get(code, hex(code))


log_file = None                                   # upkeep.LogFile, when this is the program and not a test


def log(*args):
    line = " ".join((time.strftime("%Y-%m-%d %H:%M:%S"), *map(str, args)))
    print(line, flush=True)
    upkeep.lately.append(line)
    if log_file:
        log_file.write(line)


def account_key(base, secret):
    return hashlib.sha256(b"HDPS4 online key v1\0" + ("%s.%s" % (base, secret)).encode()).digest()


def account_id(base):
    """The PSN account ID a player's game uses (online_lobby_client.c mo_account): 0x4845 and the low 48 bits of xuidBase."""
    return 0x4845 << 48 | int(base) & 0xFFFFFFFFFFFF


def proof(key, label, client_nonce, server_nonce, base, version):
    """32 bytes; every field has a fixed size."""
    return hashlib.sha256(key + label + client_nonce + server_nonce + struct.pack("<QQ", int(base), version)).digest()


class Accounts:
    """The website's player list, read again when the file changes; and the players with an account file of this server (own, set by logins_and_friends.Store)."""
    own = staticmethod(lambda base: None)

    def __init__(self, path):
        self.path, self.stamp, self.players, self.checked, self.fault = path, None, {}, 0.0, None

    def get(self, base):
        now = time.monotonic()
        if now - self.checked > 2 or not self.players:
            self.checked = now
            try:
                st = os.stat(self.path)
                if (st.st_mtime_ns, st.st_size) != self.stamp:
                    with open(self.path, encoding="utf-8") as f:
                        self.players = {str(k): v for k, v in json.load(f).items() if isinstance(v, dict)}
                    self.stamp = (st.st_mtime_ns, st.st_size)
                self.fault = None
            except (OSError, ValueError, AttributeError) as error:
                if type(error) is not self.fault:          # once, not every time
                    self.fault = type(error)
                    log("there is no player list of the other server at %s; logins made here work" % self.path if self.fault is FileNotFoundError else
                        "player list not read (%s); keeping the last one" % self.fault.__name__)
        r = self.players.get(str(base))
        return r if r and r.get("secret") else self.own(str(base))


class Reader:
    def __init__(self, data):
        self.d, self.i = data, 0

    def take(self, fmt):
        s = struct.Struct("<" + fmt)
        if self.i + s.size > len(self.d):
            raise Bad("short message")
        v = s.unpack_from(self.d, self.i)
        self.i += s.size
        return v[0] if len(v) == 1 else v

    def count(self, most):
        n = self.take("B")
        if n > most:
            raise Bad("list too long")
        return n

    def bytes(self, n):
        if self.i + n > len(self.d):
            raise Bad("short message")
        self.i += n
        return bytes(self.d[self.i - n:self.i])

    def bin(self):
        attr, n = self.take("HH")
        if n > MAX_ATTR_SIZE:
            raise Bad("attribute too big")
        return attr, self.bytes(n)

    def bins(self):
        return dict(self.bin() for _ in range(self.count(MAX_ATTRS)))

    def ints(self):
        return dict(self.take("HI") for _ in range(self.count(MAX_ATTRS)))

    def end(self):
        if self.i != len(self.d):
            raise Bad("long message")


class Group:
    def __init__(self, slots, has_label, label, has_password):
        self.slots, self.has_label, self.label, self.has_password = slots, has_label, label, has_password


class Who:
    """One of the people at a console: the signed-in account's own player (user 0) or a further one."""

    def __init__(self, context, account, name, own_name):
        self.context, self.account, self.name, self.own_name = context, account, name, own_name


class Console:
    """A game with one or more members in a room. Paths lead from console to console."""

    def __init__(self, player, number, invited):
        self.player, self.number, self.invited = player, number, invited


class Member:
    def __init__(self, player, who, number, slot, team, flags, group, bins, tick):
        self.player, self.id, self.slot, self.team, self.flags, self.group = player, number, slot, team, flags, group
        self.context, self.account, self.name, self.own_name = who.context, who.account, who.name, who.own_name
        self.bins = {k: (tick, v) for k, v in bins.items()}
        self.tick = tick

    def event(self, room, event, shape, block):
        self.player.send(ROOM_EVENT, struct.pack("<QHHH2x", room.id, event, shape, self.context) + block)


class Room:
    def __init__(self, room_id, version):
        self.id, self.version = room_id, version
        self.members, self.owner, self.next_member = [], None, 1
        self.max_slot = self.world = self.lobby = self.flags = 0
        self.password, self.password_slots = None, 0
        self.groups, self.internal = [], {}
        self.ext_int, self.ext_search_bin, self.ext_bin = {}, {}, {}
        self.consoles, self.next_console = {}, 1  # by player (= connection)
        self.pairs = {}                           # by the numbers of two consoles
        self.code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
        self.invited = set()                      # accounts let in once although the room is closed or has a password

    def other_data(self, player):
        """Has this player other delivered event data than the lobby? Their games would drift apart."""
        theirs = self.ext_int.get(DATA_HASH)
        return theirs is not None and player.data_hash is not None and theirs != player.data_hash

    def live_flags(self):
        return self.flags & ~F_FULL | (F_FULL if len(self.members) >= self.max_slot else 0)

    def slot_mask(self):
        return sum(1 << m.slot for m in self.members)

    def group_members(self, number):
        return sum(m.group == number for m in self.members)

    def at(self, player, context=None):
        """the members at this console, or the one of this context"""
        if context is None:
            return [m for m in self.members if m.player is player]
        return next((m for m in self.members if m.player is player and m.context == context), None)

    def add(self, player, who, team, flags, label, bins):
        group = next((i + 1 for i, g in enumerate(self.groups) if g.has_label and g.label == label), 0) if label else 0
        if group and self.group_members(group) >= self.groups[group - 1].slots:
            raise Refuse(E_FULL)
        slot = next(i for i in range(64) if not self.slot_mask() >> i & 1)
        m = Member(player, who, self.next_member, slot, team, flags & 0x7FFFFFFF, group, bins, tick())
        self.next_member += 1
        self.members.append(m)
        if player not in self.consoles:
            self.consoles[player] = Console(player, self.next_console, player.account in self.invited)
            self.next_console += 1
        player.room = self
        return m


def tick():
    """SceRtcTick: microseconds since year 1"""
    return int((time.time() + 62135596800) * 1000000)


class Pair:
    """Two consoles of a room looking for a path to each other."""

    def __init__(self, room, a, b):
        self.room, self.sides = room, (a, b)
        self.token = secrets.token_bytes(8)
        self.direct = {}                          # console number -> (address, port) that console reaches the other at
        self.relay = None
        self.over_main = None                     # the Budget of a relay over the server's own port
        self.state = "looking"
        self.timer = None

    def other(self, m):
        return self.sides[1] if m is self.sides[0] else self.sides[0]


def seen_from(addr):
    """the address a game's packet came from, in network order: the game needs its own as others see it"""
    return socket.inet_aton(addr[0]) + struct.pack(">H", addr[1])


class Budget:
    """how much each side of a pair may send over the server"""
    RATE = 200000                                 # bytes a second each way; the game needs far less

    def __init__(self):
        self.sides = [[self.RATE, time.monotonic()] for _ in range(2)]

    def allows(self, i, size):
        left, now = self.sides[i], time.monotonic()
        left[0] = min(self.RATE, left[0] + (now - left[1]) * self.RATE)
        left[1] = now
        if size > 1500 or left[0] < size:
            return False
        left[0] -= size
        return True


class Relay(asyncio.DatagramProtocol):
    """One UDP port for one pair, when the server's own port already serves one of the two (Server.relay_over_main). Each side is known by its hello
    to this port; everything else they send goes to the other side unchanged (the PS4's own P2P header included)."""

    def __init__(self, pair):
        self.pair, self.seen, self.transport, self.budget = pair, {}, None, Budget()

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        head, body = split_udp(data)
        if body is not None and len(body) == 21 and body[4] == U_HELLO:
            for i, m in enumerate(self.pair.sides):
                if hmac.compare_digest(m.player.udp_token, body[5:21]):
                    self.seen[i] = addr
                    self.transport.sendto(head + UDP_MAGIC + bytes([U_ACK]) + seen_from(addr), addr)
            return
        for i in (0, 1):
            if self.seen.get(i) == addr and (1 - i) in self.seen:
                if self.budget.allows(i, len(data)):
                    self.transport.sendto(data, self.seen[1 - i])
                return


class PortTest(asyncio.DatagramProtocol):
    """check_ports.py asks from outside whether UDP gets through: for some seconds the relay ports that no game uses answer it, and only who knows the word.
    The answer is the question itself, so nobody can use it to send more at somebody else."""
    SECONDS = 20

    def __init__(self):
        self.word, self.until, self.open, self.taken = secrets.token_bytes(16), time.monotonic() + self.SECONDS, {}, []

    def answers(self, body):
        return len(body) == 21 and body[4] == U_TEST and time.monotonic() < self.until and hmac.compare_digest(body[5:], self.word)

    class Port(asyncio.DatagramProtocol):
        def __init__(self, test):
            self.test, self.closed = test, asyncio.get_running_loop().create_future()

        def connection_made(self, transport):
            self.transport = transport

        def datagram_received(self, data, addr):
            if data[:4] == UDP_MAGIC and self.test.answers(data):
                self.transport.sendto(data, addr)

        def connection_lost(self, why):
            if not self.closed.done():
                self.closed.set_result(None)

    async def end(self):
        """every port is free again when this is over"""
        ports, self.open = list(self.open.values()), {}
        for p in ports:
            p.transport.close()
        for p in ports:
            await p.closed


def split_udp(data):
    """(P2P header to answer with, our message or None). A PS4 P2P datagram: ff, flags (0x83 = plain datagram, 0x20
    more when 4 bytes of the title's communication ID follow the ports), source and destination virtual port. The
    answer needs the ports swapped and the same flags and ID (shadPS4 p2p_codec.cpp)."""
    if data[:4] == UDP_MAGIC:
        return b"", data
    if len(data) > 6 and data[0] == 0xFF and data[1] in (0x83, 0xA3):
        end = 10 if data[1] & 0x20 else 6
        if data[end:end + 4] == UDP_MAGIC:
            return data[:2] + data[4:6] + data[2:4] + data[6:end], data[end:]
    return b"", None


class Player:
    def __init__(self, server, reader, writer):
        self.server, self.reader, self.writer = server, reader, writer
        self.address = writer.get_extra_info("peername")[0]
        self.base = self.name = self.own_name = None
        self.account = self.version = 0
        self.by_login = False                     # signed in through shadPS4, not with an account file
        self.udp_token = secrets.token_bytes(16)
        self.udp = None                           # public (address, port) of the game's P2P port
        self.lan = None
        self.room = None
        self.data_hash = None
        self.last_search = self.last_refusal = ""
        self.budget, self.budget_at = 60.0, time.monotonic()
        self.coming = {}                          # the save on its way here: {place: bytes so far}
        self.coming_guest = 0

    def send(self, kind, body=b"", request=0):
        if self.writer.is_closing():
            return
        self.writer.write(HEAD.pack(HEAD.size + len(body), kind, 0, request) + body)
        if self.writer.transport.get_write_buffer_size() > 1 << 20:      # does not read any more
            self.writer.transport.abort()

    async def frame(self, seconds, head=None):
        head = head or await asyncio.wait_for(self.reader.readexactly(HEAD.size), seconds)
        size, kind, zero, request = HEAD.unpack(head)
        if not HEAD.size <= size <= MAX_FRAME or zero:
            raise Bad("size")
        body = await asyncio.wait_for(self.reader.readexactly(size - HEAD.size), 10)
        now = time.monotonic()
        self.budget = min(60.0, self.budget + (now - self.budget_at) * 30) - (0.1 if kind == SAVE_PUT else 1)          # a save comes in many pieces
        self.budget_at = now
        if self.budget < 0:
            raise Bad("too many messages")
        return kind, request, body

    async def find(self, ports=False):
        """GET /hd/ports: check_ports.py. GET /hd/find: a game that knows this server by its name asks for the number (find_server_by_name.c)"""
        try:
            rest = await asyncio.wait_for(self.reader.readuntil(b"\r\n\r\n"), 10)
        except (asyncio.LimitOverrunError, asyncio.IncompleteReadError):
            raise Bad("web request") from None
        if len(rest) > 4096 or not rest.startswith((b" HTTP/1.1\r\n", b" HTTP/1.0\r\n") if not ports else b"s HTTP/1.1\r\n"):
            raise Bad("web request")
        body = json.dumps(await self.server.test_ports()).encode() if ports else self.server.place(self.writer).encode() + b"\n"
        self.writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)

    async def sign_in(self):
        head = await asyncio.wait_for(self.reader.readexactly(HEAD.size), 10)
        if head == b"GET /hd/find":
            return await self.find()
        if head == b"GET /hd/port":
            return await self.find(ports=True)
        kind, _, body = await self.frame(10, head)
        if kind != HELLO:
            raise Bad("no hello")
        r = Reader(body)
        protocol, version, base = r.take("IIQ")
        nonce = r.bytes(16)
        r.end()
        address = self.writer.get_extra_info("peername")[0]
        if protocol != PROTOCOL:
            self.server.shadnet.say("version " + address, "a game at %s refused: its patch speaks version %d, this server %d. Both have to be of the same release" % (address, protocol, PROTOCOL))
            if protocol < 100 and str(base) in self.server.shadnet.store.known():
                self.server.news.tell(base, "Your game was refused: its online patch is %s than this server. %s" % (
                    ("older", "Make a new patch with the newest patch maker.") if protocol < PROTOCOL else ("newer", "The server's owner has to update it.")))
            return self.send(REFUSED, struct.pack("<I", R_VERSION))
        challenge = secrets.token_bytes(16)
        self.send(CHALLENGE, challenge)
        kind, _, body = await self.frame(10)
        if kind != PROOF:
            raise Bad("no proof")
        r = Reader(body)
        given, own_name, lan = r.bytes(32), r.bytes(16), r.bytes(4)
        r.end()
        record, net = self.server.accounts.get(base), self.server.shadnet
        once = net.key_of(str(base))            # shadPS4 has just fetched one for this player: it is this or the account file's
        # an unknown player costs the same time and gets the same answer as a wrong key
        key = account_key(base, record["secret"] if record else "-")
        by_login = bool(once) and hmac.compare_digest(given, proof(once, b"client", nonce, challenge, base, version))
        right = hmac.compare_digest(given, proof(key, b"client", nonce, challenge, base, version))
        if by_login:
            key = once
            net.key_used(str(base))
        if self.server.banned.player(str(base)) and (by_login or record and right):
            self.server.shadnet.say("banned %d" % base, "the game of %s at %s refused: banned" % (net.store.name(str(base)), address))
            return self.send(REFUSED, struct.pack("<I", R_ACCOUNT))
        if not by_login and not (record and right):
            self.server.shadnet.say("account %d" % base, "the game of %s at %s refused: %s" % (
                net.store.name(str(base)) if str(base) in net.store.known() else "an unknown player", address, "its account file is not the one this server has" if record else
                "this server has no account file of that player, and shadPS4 has asked for no key"))
            if str(base) in net.store.known():
                self.server.news.tell(base, "Your game was refused: its account is not the one this server has. On a PS4, get your account file here and make the patch again with it. "
                                            "In shadPS4, close it and start it again.")
            return self.send(REFUSED, struct.pack("<I", R_ACCOUNT))
        self.base, self.version, self.account, self.by_login = str(base), version, account_id(base), by_login
        tag = net.store.name(str(base)) if by_login else "".join(c for c in str(record.get("gamertag") or "") if " " <= c <= "~")[:16].strip()
        self.name = tag or "Player"
        self.own_name = own_name.split(b"\0")[0].decode("ascii", "replace") or self.name
        self.lan = socket.inet_ntoa(lan)
        self.server.arrived(self)
        self.send(WELCOME, proof(key, b"server", nonce, challenge, base, version) + self.udp_token)
        return True

    async def run(self):
        if not await self.sign_in():
            await self.writer.drain()
            return
        while True:
            kind, request, body = await self.frame(50)          # a game says something every 15 seconds: one that is gone leaves its lobby
            if kind == PING:
                self.send(PONG)
            elif kind == REQUEST:
                self.answer(request, body)
            elif kind == PROBE_OK:
                room, number, address, port = Reader(body).take("QH4sH")
                if self.room and self.room.id == room:
                    self.server.direct_found(self, number, socket.inet_ntoa(address), socket.ntohs(port))
            elif kind == JEWELS:
                r = Reader(body)
                guest, amount, number = r.take("IIQ")
                r.end()
                if self.server.players.get(self.base) is self:       # not from a connection that was replaced
                    self.send(JEWELS_ARE, struct.pack("<II", *self.server.jewels.ask(self.base, guest, amount, number)), request)
            elif kind in (SAVES_ASK, SAVE_GET, SAVE_PUT, SAVE_COMMIT, EVENTS_ASK, EVENT_GET):
                if self.server.players.get(self.base) is not self:
                    raise Bad("replaced")
                answer = await self.save_or_event(kind, Reader(body), body)
                if answer is not None:
                    await self.send_data(answer, request)
            else:
                raise Bad("unknown message")
            await self.writer.drain()

    async def send_data(self, data, request):
        """an answer of any size, in pieces; empty = not to be had now"""
        for at in range(0, len(data) or 1, PIECE):
            self.send(DATA, struct.pack("<II", len(data), at) + data[at:at + PIECE], request)
            await asyncio.wait_for(self.writer.drain(), 60)

    async def save_or_event(self, kind, r, body):
        store, shelf = self.server.saves, self.server.events
        if kind == EVENTS_ASK:
            r.end()
            files = shelf.files()
            return struct.pack("<I", store.id) + b"".join(struct.pack("<I8s", *files[i][1:]) if i in files else bytes(12) for i in range(len(events.NAMES)))
        if kind == EVENT_GET:
            place, mark = r.take("I8s")
            r.end()
            return shelf.content(place, mark)
        guest = r.take("I") if kind == SAVES_ASK else None
        if kind == SAVES_ASK:
            r.end()
            await self.server.sync.sync(self.base, guest)                # what was played on the PC since; if that fails, the save that is here counts
            have = store.read(self.base, guest)
            return b"" if have is None else struct.pack("<II5I5I", store.id, have[0], *map(len, have[2]), *map(saves.crc, have[2]))
        if kind == SAVE_GET:
            guest, place = r.take("II")
            r.end()
            have = store.read(self.base, guest)
            if not 1 <= place <= saves.PLACES:
                raise Bad("save place")
            self.server.sync.fetched(self.base, guest)
            return b"" if have is None else have[2][place - 1]
        if kind == SAVE_PUT:
            guest, place, at = r.take("III")
            data = body[12:]
            if not 1 <= place <= saves.PLACES or not 0 < len(data) <= PIECE:
                raise Bad("save piece")
            if guest != self.coming_guest:
                self.coming, self.coming_guest = {}, guest
            if not at:
                self.coming[place] = b""
            if len(self.coming.get(place, b"")) != at or at + len(data) > saves.MOST:
                raise Bad("save piece")
            self.coming[place] += data
            return None
        guest, rev, age, mask, *sizes = r.take("9I")
        r.end()
        came, self.coming = self.coming if guest == self.coming_guest else {}, {}
        given = {i: came.get(i + 1, b"") if sizes[i] else b"" for i in range(saves.PLACES) if mask >> i & 1}
        if not given or mask >> saves.PLACES or any(len(d) != sizes[i] for i, d in given.items()):
            raise Bad("save not complete")
        answer, rev = store.commit(self.base, guest, rev, age, given)
        if answer == saves.TAKEN:
            self.server.sync.soon(self.base, guest)
        elif answer == saves.OLDER:
            self.server.news.tell(self.base, "Your game sent a save, but the one on the server counts: it is newer, or you chose it here. Your game loads that one at the title screen. The other one is under Earlier saves.")
        return struct.pack("<II", answer, rev)

    def answer(self, request, body):
        r = Reader(body)
        op, context = r.take("HH")
        do = self.server.requests.get(op)
        if not do or not 1 <= context <= MAX_CONTEXT:
            raise Bad("unknown request")
        after = None
        try:
            shape, block, after = do(self, r, context)
            code = 0
        except Refuse as refused:
            shape, block, code = layouts.NONE, b"", refused.code
            report = "%s could not %s: %s" % (self.name, WORDS[op], refused.why)
            if report != self.last_refusal:       # a game can ask again and again
                self.last_refusal = report
                log(report)
                self.server.news.tell(self.base, "Your game could not %s: %s." % (WORDS[op], refused.why))
        self.send(REPLY, struct.pack("<HHI", op, shape, code) + block, request)
        if after:
            after()


def free_name(name, taken):
    plain, n = name, 2
    while name.lower() in taken:
        name, n = "%s_%d" % (plain[:15 - len(str(n))], n), n + 1
    return name


class Server(asyncio.DatagramProtocol):
    def __init__(self, config=None):
        self.config = dict(DEFAULTS, **(config or {}))
        if self.config["publicAddress"]:
            ipaddress.IPv4Address(self.config["publicAddress"])        # a mistake stops the server at its start
        self.accounts = Accounts(self.config["accounts"])
        self.jewels = jewels.Jewels(self.config["jewels"], log)
        self.saves = saves.Saves(self.config["saves"], log)
        self.sync = sync_with_windurango.Sync(self.accounts, self.saves, self.jewels, log)
        self.events = events.Events(self.config["events"], log)
        self.players, self.rooms = {}, {}         # by xuidBase; by room id
        self.shadnet = shadnet.ShadNet(self, log)
        self.banned = upkeep.Banned(self, self.config["banned"], log)
        self.news = upkeep.News()
        self.per_address, self.connections = {}, 0
        self.next_room = 1 << 32 | secrets.randbits(24) << 8     # above every offline room number (online_lobby_client.c)
        self.udp, self.tcp = None, None
        self.relays = {}
        self.port_test, self.udp_heard = None, False         # udp_heard: some game's UDP has come in since the start
        self.main = {}                            # relayed over our own UDP port: a player's (address, port) -> (pair, 0 or 1)
        self.requests = {SEARCH: self.search, CREATE: self.create, JOIN: self.join, LEAVE: self.leave_request,
                         EXT_LIST: self.ext_list, SET_EXTERNAL: self.set_external, SET_INTERNAL: self.set_internal,
                         GET_INTERNAL: self.get_internal}

    game_number = staticmethod(account_id)

    # ---- connections
    async def start(self):
        loop = asyncio.get_running_loop()
        self.tcp = await asyncio.start_server(self.connected, self.config["listen"], self.config["port"], limit=MAX_FRAME * 2)
        self.web = web.Web(self, proof, account_key)
        if self.config["webPort"]:
            await self.web.start(self.config["webListen"], self.config["webPort"])
        await self.shadnet.start()
        self.again = [loop.create_task(self.sync.run()), loop.create_task(self.banned.run())]
        self.udp, _ = await loop.create_datagram_endpoint(lambda: self, (self.config["listen"], self.config["port"]))
        log("Happy Dungeons online server on %s port %d (TCP and UDP), relay ports %d-%d" % (
            self.config["listen"], self.config["port"], *self.config["relayPorts"]))
        log("%d event files for the games now, from the folder %s" % (len(self.events.files()), self.config["events"]))

    async def stop(self):
        await self.end_port_test()
        for task in self.again:
            task.cancel()
        await asyncio.gather(*self.sync.tasks, return_exceptions=True)
        self.tcp.close()
        if self.config["webPort"]:
            self.web.tcp.close()
        self.shadnet.stop()
        for p in list(self.players.values()):
            p.writer.transport.abort()
        await asyncio.sleep(0.05)
        for room in list(self.rooms.values()):
            for pair in list(room.pairs.values()):
                self.end_pair(pair)
        self.udp.close()

    def place(self, writer):
        """"HD1 <a.b.c.d> <port>": where games reach this server, for one that knows it by name only"""
        mine, theirs = self.config["publicAddress"] or writer.get_extra_info("sockname")[0], writer.get_extra_info("peername")[0]
        if ipaddress.ip_address(mine).is_private and not ipaddress.ip_address(theirs).is_private:
            self.shadnet.say("place", "a game asked for this server's number and got %s, a private one: set publicAddress in the config" % mine)
        return "HD1 %s %d" % (mine, self.config["port"])

    async def test_ports(self):
        """what check_ports.py has to try, and the word for it. A test that runs already is shared; a lobby that needs a port ends it"""
        t = self.port_test
        if not t or time.monotonic() > t.until - 12:
            if self.shadnet.slow_down("ports", 10):
                return {"wait": 60}
            await self.end_port_test()
            t = self.port_test = PortTest()
            for port in range(self.config["relayPorts"][0], self.config["relayPorts"][1] + 1):
                if port in self.relays or self.port_test is not t:
                    continue
                try:
                    _, t.open[port] = await asyncio.get_running_loop().create_datagram_endpoint(lambda: PortTest.Port(t), (self.config["listen"], port))
                except OSError:
                    t.taken.append(port)
            if self.port_test is t:
                asyncio.get_running_loop().call_later(t.SECONDS, lambda: asyncio.ensure_future(self.end_port_test(t)))
            else:
                await t.end()
        return {"word": t.word.hex(), "port": self.config["port"], "relay": sorted(t.open), "inUse": sorted(self.relays), "taken": t.taken, "shadPS4": [p for p in (self.config["shadnetPort"], self.config["shadnetWebPort"]) if p]}

    async def end_port_test(self, one=None):
        t = self.port_test
        if t and one in (None, t):
            self.port_test = None
            await t.end()

    async def connected(self, reader, writer):
        address = writer.get_extra_info("peername")[0]
        if self.connections >= self.config["maxConnections"] \
                or self.per_address.get(address, 0) >= self.config["maxPerAddress"]:
            self.shadnet.say("full " + address, "a game at %s turned away: too many connections (maxConnections, maxPerAddress)" % address)
            writer.transport.abort()
            return
        if self.banned.address(address):
            writer.transport.abort()
            return
        self.connections += 1
        self.per_address[address] = self.per_address.get(address, 0) + 1
        writer.get_extra_info("socket").setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        player = Player(self, reader, writer)
        why = "left"
        try:
            await player.run()
        except Bad as bad:
            why = "bad message: %s" % bad
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except (asyncio.TimeoutError, TimeoutError):
            why = "silent"
        except asyncio.CancelledError:
            why = "server stopping"
        except Exception:
            why = "a fault in the server"
            upkeep.fault(log, "in the connection of %s" % (player.name or address))
        finally:
            self.connections -= 1
            self.per_address[address] -= 1
            if not self.per_address[address]:
                del self.per_address[address]
            self.all_leave(player, CAUSE_GONE)
            if player.base and self.players.get(player.base) is player:
                del self.players[player.base]
                self.shadnet.refresh()
            if player.base:
                log("%s signed out (%s), %d online" % (player.name, why, len(self.players)))
            elif why != "left":
                log("connection from %s ended (%s)" % (address, why))
            writer.close()

    def arrived(self, player):
        old = self.players.get(player.base)
        if old:                                   # the same account again: the newer game counts
            self.all_leave(old, CAUSE_GONE)
            old.writer.transport.abort()
        taken = {p.name.lower() for p in self.players.values() if p is not old}
        player.name = free_name(player.name, taken)      # gamertags are not unique; the names in a lobby must be
        self.players[player.base] = player
        self.news.came(player.base, "game")
        asyncio.get_running_loop().call_later(WAIT_FOR_UDP, self.is_udp_heard, player)
        self.shadnet.refresh()
        log("%s signed in, %d online" % (player.name, len(self.players)))

    def is_udp_heard(self, player):
        """A game says hello by UDP as soon as it is signed in. Silence means: every lobby with somebody it cannot reach directly will fail, and so better known before"""
        if player.udp or self.players.get(player.base) is not player:
            return
        everybody = not self.udp_heard
        log("%s is signed in, but nothing comes from that game by UDP to port %d%s" % (player.name, self.config["port"],
            ", and since the start nothing from anybody: is the port open for UDP, in the firewall and in the one of the server's provider? check_ports.py tells" if everybody else ""))
        self.news.tell(player.base, "The server hears nothing from your game by UDP, so lobbies can fail. " + (
            "It has heard nobody yet: most likely its UDP port %d is closed. Tell its owner." % self.config["port"] if everybody else "A firewall, VPN or router on your side keeps it away."))

    # ---- UDP: where each player's P2P port is reached from outside
    def datagram_received(self, data, addr):
        head, body = split_udp(data)
        if body is None:                          # the game's own traffic
            pair, i = self.main.get(addr[:2], (None, 0))
            if pair and pair.over_main.allows(i, len(data)):
                self.udp.sendto(data, pair.sides[1 - i].player.udp)
            return
        if self.port_test and self.port_test.answers(body):
            return self.udp.sendto(data, addr)
        if len(body) != 21 or body[4] != U_HELLO:
            return
        for p in self.players.values():
            if hmac.compare_digest(p.udp_token, body[5:21]):
                was, new, p.udp = p.udp, p.udp != addr[:2], addr[:2]
                self.udp_heard = True
                self.news.came(p.base, "udp")
                if new and was in self.main:      # the router gave this player another port in the middle of a game
                    self.main[p.udp] = self.main.pop(was)
                self.udp.sendto(head + UDP_MAGIC + bytes([U_ACK]) + seen_from(addr), addr)
                if new and p.room:
                    for pair in p.room.pairs.values():
                        if p in (pair.sides[0].player, pair.sides[1].player) and pair.state == "looking":
                            self.offer(pair)
                return

    # ---- requests
    def mine(self, player, room_id):
        if not player.room or player.room.id != room_id:
            raise Refuse(E_NO_ROOM)
        return player.room

    def visible(self, player, room_id):
        room = self.rooms.get(room_id)
        if not room or room.version != player.version:
            raise Refuse(E_NO_ROOM)
        return room

    def keeps_away(self, room, player):
        """One of the people in the lobby has blocked this player, or the other way round: they do not meet unless somebody invites them."""
        return any(self.shadnet.store.blocked(c.base, player.base) for c in room.consoles if c is not player)

    def one(self, player, room_id, context):
        """the room and this person's place in it"""
        room = self.mine(player, room_id)
        m = room.at(player, context)
        if not m:
            raise Refuse(E_NO_ROOM)
        return room, m

    def who(self, player, context, r):
        """Who opens or joins a lobby: the console's user number (0 = the account's own player) and their name there."""
        user, own = r.take("I16s")
        if not user:
            return Who(context, player.account, player.name, player.own_name)
        own = "".join(c for c in own.split(b"\0")[0].decode("ascii", "replace") if " " <= c <= "~").strip()[:16] or "Player"
        # the number the game itself makes for them (online_account.c account_of)
        account = 0x4846 << 48 | (int(player.base) ^ user << 16) & 0xFFFFFFFFFFFF
        return Who(context, account, own, own)

    def name_in_lobby(self, player, who, members=()):
        """The names in a lobby must differ, also those of people at different consoles. A further player of a console does not get the name of anybody who is signed in either."""
        taken = {m.name.lower() for m in members}
        if who.account != player.account:
            taken |= {p.name.lower() for p in self.players.values()}
        who.name = free_name(who.name, taken)

    def search(self, player, r, context):
        world, lobby, start, most, flag_filter, flags = r.take("IQIIII")
        ints = [r.take("BHI") for _ in range(r.count(MAX_ATTRS))]
        bins = [(r.take("B"),) + r.bin() for _ in range(r.count(MAX_ATTRS))]
        wanted = {r.take("H") for _ in range(r.count(32))}
        r.end()
        for op, attr, value in ints:
            if attr == DATA_HASH and op == 1:
                player.data_hash = value
        found, report = [], []
        for room in self.rooms.values():
            why = self.differs(room, player, world, lobby, flag_filter, flags, ints, bins) or ("somebody there is blocked" if self.keeps_away(room, player) else "")
            if not why:
                found.append(room)
            elif room is not player.room:
                report.append("%s's lobby: %s" % (room.owner.name, why))
        report = "%s looks for a lobby (world %d; %s), %d found%s" % (
            player.name, world, ", ".join("%x %s %x" % (at, OPS.get(op, op), v) for op, at, v in ints), len(found),
            "".join("; " + x for x in report[:3]))
        if report != player.last_search:          # the game asks again and again: only what is new
            player.last_search = report
            log(report)
        start = max(1, start)
        page = found[start - 1:start - 1 + min(most or MAX_SEARCH, MAX_SEARCH)]
        return layouts.SEARCH, layouts.search(page, start, len(found), wanted), None

    @staticmethod
    def differs(room, player, world, lobby, flag_filter, flags, ints, bins):
        """Why this search does not find this room, in words for the log; "" when it does."""
        if room.version != player.version:
            return "another version of the patch"
        if room is player.room:
            return "the player's own"
        if room.world != world or lobby and room.lobby != lobby:
            return "world %d" % room.world
        if room.flags & F_HIDDEN:
            return "hidden"
        if (room.live_flags() ^ flags) & flag_filter:
            return "flags %x, wanted %x of %x" % (room.live_flags(), flags, flag_filter)
        for op, at, v in ints:
            if at not in room.ext_int or not compare(op, room.ext_int[at], v):
                return "%x is %s" % (at, "%x" % room.ext_int[at] if at in room.ext_int else "missing")
        for op, at, v in bins:
            if at not in room.ext_search_bin or not compare(op, room.ext_search_bin[at], v):
                return "data %x differs" % at
        return ""

    def create(self, player, r, context):
        who = self.who(player, context, r)
        max_slot, team, flags, world, lobby = r.take("HBIIQ")
        has_password, password, slots = r.take("B8sQ")
        groups = [Group(*r.take("IB8sB")) for _ in range(r.count(8))]
        has_label, label = r.take("B8s")
        internal, ints, search_bins, bins, member_bins = r.bins(), r.ints(), r.bins(), r.bins(), r.bins()
        r.end()
        if not 1 <= max_slot <= 4 or not 1 <= world <= 10:
            raise Refuse(E_BAD)
        self.all_leave(player, CAUSE_LEAVE)       # the game left it without saying so
        self.name_in_lobby(player, who)
        room = Room(self.next_room, player.version)
        self.next_room += 1
        room.max_slot, room.world, room.lobby, room.flags = max_slot, world, lobby, flags
        room.password, room.password_slots = (password, slots) if has_password else (None, 0)
        room.groups = groups
        room.ext_int, room.ext_search_bin, room.ext_bin = ints, search_bins, bins
        room.owner = room.add(player, who, team, 0, label if has_label else None, member_bins)
        room.internal = {k: (tick(), room.owner.id, v) for k, v in internal.items()}
        self.rooms[room.id] = room
        player.data_hash = ints.get(DATA_HASH, player.data_hash)
        log("%s opened lobby %x (world %d, %d places; %s)" % (
            who.name, room.id, world, max_slot, ", ".join("%x = %x" % x for x in sorted(ints.items()))))
        return layouts.JOIN_A, layouts.join(room, room.owner), lambda: self.tell_code(room, player)

    def tell_code(self, room, player):
        player.send(CODE, struct.pack("<Q8s", room.id, room.code.encode()))

    def invite(self, room, player):
        """The player chose this lobby on the web page: their game joins it as if they had accepted an invitation."""
        self.may_come(room, player.base)
        player.send(INVITE, struct.pack("<Q16s", room.id, room.owner.name.encode("ascii", "replace")))
        log("%s joins lobby %x from the web page" % (player.name, room.id))

    @staticmethod
    def may_come(room, base):
        """let in once, although the lobby is closed or has a password"""
        room.invited.add(account_id(base))

    def join(self, player, r, context):
        who = self.who(player, context, r)
        room_id, team, flags, has_password, password, has_label, label = r.take("QBIB8sB8s")
        bins = r.bins()
        r.end()
        room = self.visible(player, room_id)
        here = room.consoles.get(player)          # another player of this console is in the lobby already
        invited = here.invited if here else player.account in room.invited
        if room.other_data(player):
            raise Refuse(E_FORBIDDEN, "other event files than the lobby")
        if not invited and self.keeps_away(room, player):
            raise Refuse(E_FORBIDDEN, "somebody there has blocked this player, or the other way round")
        if room.flags & F_CLOSED and not invited:
            raise Refuse(E_FORBIDDEN, "the lobby is closed")
        if room.password and not invited and not here and not (has_password and hmac.compare_digest(password, room.password)):
            raise Refuse(E_PASSWORD)
        if any(m.account == who.account or m.player is player and m.context == context for m in room.members):
            raise Refuse(E_FORBIDDEN, "this player is in the lobby already")
        if len(room.members) >= room.max_slot:
            raise Refuse(E_FULL)
        if player.room is not room:
            self.all_leave(player, CAUSE_LEAVE)
        self.name_in_lobby(player, who, room.members)
        me = room.add(player, who, team, flags, label if has_label else None, bins)
        room.invited.discard(player.account)
        log("%s joined lobby %x (%d of %d)" % (who.name, room.id, len(room.members), room.max_slot))

        def tell():
            self.tell_code(room, player)
            for m in list(room.members):
                if m is not me:
                    m.event(room, MEMBER_JOINED, layouts.MEMBER_UPDATE_A, layouts.member_update(room, me, m.player, 0))
            mine = room.consoles.get(player)
            for other in list(room.consoles.values()):
                if mine and other is not mine:
                    self.connect(room, other, mine, me)
        return layouts.JOIN_A, layouts.join(room, me), tell

    def leave_request(self, player, r, context):
        room_id = r.take("Q")
        r.end()
        self.remove(*self.one(player, room_id, context), CAUSE_LEAVE)
        return layouts.LEAVE, layouts.leave(room_id), None

    def ext_list(self, player, r, context):
        ids = [r.take("Q") for _ in range(r.count(MAX_SEARCH))]
        wanted = {r.take("H") for _ in range(r.count(32))}
        r.end()
        rooms = [self.rooms[i] for i in dict.fromkeys(ids) if i in self.rooms and self.rooms[i].version == player.version]
        return layouts.EXT_LIST, layouts.ext_list(rooms, wanted), None

    def set_external(self, player, r, context):
        room = self.mine(player, r.take("Q"))
        ints, search_bins, bins = r.ints(), r.bins(), r.bins()
        r.end()
        if room.owner.player is not player:
            raise Refuse(E_FORBIDDEN)
        for have, new in ((room.ext_int, ints), (room.ext_search_bin, search_bins), (room.ext_bin, bins)):
            merge(have, new)
        return layouts.NONE, b"", None

    def set_internal(self, player, r, context):
        room_id, flag_filter, flags = r.take("QII")
        bins = r.bins()
        r.end()
        room, me = self.one(player, room_id, context)
        owner = room.owner.player is player
        if flag_filter and not owner:
            raise Refuse(E_FORBIDDEN)
        old = room.live_flags()
        merge(room.internal, {k: (tick(), me.id, v) for k, v in bins.items()})
        room.flags = room.flags & ~flag_filter | flags & flag_filter

        def tell():
            for m in list(room.members):
                m.event(room, ROOM_DATA, layouts.ROOM_DATA_UPDATE, layouts.room_data_update(room, old, list(bins)))
        return layouts.NONE, b"", tell

    def get_internal(self, player, r, context):
        room_id = r.take("Q")
        r.end()
        return layouts.JOIN, layouts.join(*self.one(player, room_id, context), old_style=True), None

    # ---- members
    def all_leave(self, player, cause):
        """everybody at this console; the owner last, so that the lobby is not handed to someone who leaves as well"""
        room = player.room
        if room:
            for m in sorted(room.at(player), key=lambda m: m is room.owner):
                self.remove(room, m, cause)

    def remove(self, room, m, cause):
        if m not in room.members:
            return
        was_owner = room.owner is m
        news = {o: layouts.member_update(room, m, o.player, cause) for o in room.members if o is not m}
        room.members.remove(m)
        for o, block in news.items():
            o.event(room, MEMBER_LEFT, layouts.MEMBER_UPDATE_A, block)
        if not room.at(m.player):                 # the last one at this console: its paths are over
            number = room.consoles.pop(m.player).number
            m.player.room = None
            for key in [k for k in room.pairs if number in k]:
                pair = room.pairs.pop(key)
                self.end_pair(pair)
                for side in pair.sides:
                    if side.number != number:
                        self.path(pair, side, 0)
        log("%s left lobby %x" % (m.name, room.id))
        if not room.members:
            self.rooms.pop(room.id, None)
        elif was_owner:
            if room.flags & F_AUTO_GRANT:
                self.set_owner(room, room.members[0], m.id)
            else:
                for o in list(room.members):
                    o.event(room, DESTROYED, layouts.ROOM_UPDATE, layouts.room_update(cause))
                    o.player.room = None
                for pair in room.pairs.values():
                    self.end_pair(pair)
                self.rooms.pop(room.id, None)

    def set_owner(self, room, m, old_id=None):
        old_id = room.owner.id if old_id is None else old_id
        room.owner = m
        for o in room.members:
            o.event(room, OWNER_CHANGED, layouts.OWNER_UPDATE, layouts.owner_update(old_id, m.id))

    def kick(self, room, m):
        """Not used by the game (it never sends a kick); for the server and its web page."""
        self.remove(room, m, CAUSE_KICK)
        m.event(room, KICKED, layouts.ROOM_UPDATE, layouts.room_update(CAUSE_KICK))

    # ---- paths between players
    def connect(self, room, a, b, member):
        """Member has just joined at console b. Between two consoles there is one path, however many people sit there; it is told for each two of them.
        People at one console need none (the game knows them by their address: MemberStart_Script 0xc5d000)."""
        pair = room.pairs.get((a.number, b.number)) or room.pairs.get((b.number, a.number))
        if pair:
            if pair.state in ("direct", "relay", "failed"):
                self.links(pair, pair.state != "failed", member)
            return
        pair = Pair(room, a, b)
        room.pairs[(a.number, b.number)] = pair
        self.offer(pair)
        pair.timer = asyncio.get_running_loop().create_task(self.watch(pair))

    @staticmethod
    def links(pair, up, only=None):
        """tells everybody at both consoles that they reach (or do not reach) each of the others"""
        room = pair.room
        for side in pair.sides:
            other = pair.other(side)
            for me in room.at(side.player):
                for m in room.at(other.player):
                    if only is None or only in (me, m):
                        me.player.send(LINK, struct.pack("<QHHHH", room.id, me.context, m.id, other.number, up))

    def offer(self, pair):
        """Tells both sides where the other might be reached; they try all places at once."""
        for m in pair.sides:
            o = pair.other(m).player
            places = []
            if o.udp and m.player.udp and not self.config["forceRelay"]:
                places.append(o.udp)
                if o.udp[0] == m.player.udp[0] and o.lan not in ("0.0.0.0", "127.0.0.1", o.udp[0]):
                    places += [(o.lan, p) for p in dict.fromkeys((3658, o.udp[1]))]      # behind the same router: also the home network address, with the usual port and with
                                                  # the one we see (shadPS4 has it in its settings, "P2P Port")
            m.player.send(PEER, struct.pack("<QHH8s", pair.room.id, pair.other(m).number, len(places), pair.token)
                          + b"".join(socket.inet_aton(h) + struct.pack(">H2x", p) for h, p in places))

    def direct_found(self, player, number, address, port):
        room = player.room
        me = room.consoles[player]
        pair = room.pairs.get((me.number, number)) or room.pairs.get((number, me.number))
        if not pair or pair.state != "looking" or self.config["forceRelay"]:
            return
        other = pair.other(me).player
        # only an address we know that player by (or their home network): no pointing the game at someone else
        if (address, port) != other.udp and address != other.lan:
            return
        pair.direct[me.number] = (address, port)
        if len(pair.direct) == 2:
            pair.state = "direct"
            for m in pair.sides:
                self.path(pair, m, 2, *pair.direct[m.number])
            self.links(pair, True)

    def path(self, pair, m, status, address="0.0.0.0", port=0):
        m.player.send(PATH, struct.pack("<QHH", pair.room.id, pair.other(m).number, status) + socket.inet_aton(address)
                      + struct.pack(">H2x", port))

    def relay_over_main(self, pair):
        """Relay this pair over the server's own UDP port: both have reached it already, so no firewall can be in the way, and no further port has to be open.
        A game knows the others by address and port (MemberStart_Script 0xc5d000), so for each player this port can stand for one other console only."""
        places = [side.player.udp for side in pair.sides]
        if pair.state != "looking" or None in places or places[0] == places[1] or any(p in self.main for p in places):
            return False
        pair.over_main, pair.state = Budget(), "relay"
        for i, place in enumerate(places):
            self.main[place] = pair, i
        self.relay_works(pair, self.config["port"])
        return True

    def relay_works(self, pair, port):
        for m in pair.sides:                      # 0.0.0.0 = the server's own address, as the game knows it
            self.path(pair, m, 2, "0.0.0.0", port)
        self.links(pair, True)

    async def watch(self, pair):
        names = "%s - %s" % tuple(m.player.name for m in pair.sides)
        await asyncio.sleep(0 if self.config["forceRelay"] else self.config["directSeconds"])
        port = None
        if pair.state == "looking" and not self.relay_over_main(pair):
            port = await self.open_relay(pair)
            if port:
                for m in pair.sides:
                    self.path(pair, m, 1, "0.0.0.0", port)
            end = time.monotonic() + self.config["relaySeconds"]
            while time.monotonic() < end and pair.state == "looking":
                if pair.relay and len(pair.relay.seen) == 2:
                    pair.state = "relay"
                    self.relay_works(pair, port)
                elif self.relay_over_main(pair):  # the hello of one of them came late, or a place on our own port is free again
                    self.close_relay(pair)
                    port = None
                await asyncio.sleep(0.05)
        missing = ""
        if pair.state == "looking":
            deaf = [side.player.name for side in pair.sides if not side.player.udp]
            unseen = [side.player.name for i, side in enumerate(pair.sides) if pair.relay and i not in pair.relay.seen]
            missing = ": nothing came by UDP to port %d from %s" % (self.config["port"], " and ".join(deaf)) if deaf else \
                ": nothing came by UDP to port %d from %s. Is it open in the firewall, and in the one of the server's provider?" % (port, " and ".join(unseen)) if unseen else ""
            pair.state = "failed"
            self.links(pair, False)
            for i, m in enumerate(pair.sides):
                other, mute = pair.sides[1 - i].player.name, deaf or unseen
                self.news.tell(m.player.base, "No connection to %s. %s" % (other, "The server heard nothing from either of you by UDP: most likely its UDP ports are not open. Tell its owner." if len(mute) > 1 else
                    "The server heard nothing from your game by UDP: a firewall, VPN or router on your side keeps it away." if m.player.name in mute else
                    "The server heard nothing from %s by UDP: a firewall, VPN or router over there keeps it away." % other if mute else "Try again, or play over another network."))
            for m in pair.sides:
                self.path(pair, m, 0)
        log("%s: %s%s" % (names, {"direct": "connected directly", "relay": "connected through the relay, port %d" % (port or self.config["port"]),
                                  "failed": "no connection"}.get(pair.state, pair.state), missing))

    async def open_relay(self, pair):
        await self.end_port_test()
        first, last = self.config["relayPorts"]
        for port in range(first, last + 1):
            if port in self.relays:
                continue
            self.relays[port] = pair
            try:
                _, relay = await asyncio.get_running_loop().create_datagram_endpoint(
                    lambda: Relay(pair), (self.config["listen"], port))
            except OSError:
                del self.relays[port]
                continue
            pair.relay, pair.port = relay, port
            if pair.state == "ended":             # someone left meanwhile
                self.end_pair(pair)
                return None
            return port
        log("no relay port left")
        return None

    def end_pair(self, pair):
        pair.state = "ended"
        if pair.timer and pair.timer is not asyncio.current_task():
            pair.timer.cancel()
        if pair.over_main:
            self.main = {k: v for k, v in self.main.items() if v[0] is not pair}
        self.close_relay(pair)

    def close_relay(self, pair):
        if pair.relay:
            pair.relay.transport.close()
            self.relays.pop(pair.port, None)
            pair.relay = None


OPS = {1: "=", 2: "!=", 3: "<", 4: "<=", 5: ">", 6: ">="}


def compare(op, have, want):
    return {1: have == want, 2: have != want, 3: have < want, 4: have <= want, 5: have > want, 6: have >= want}.get(op, False)


def merge(have, new):
    if len(have.keys() | new.keys()) > MAX_ATTRS * 2:
        raise Refuse(E_BAD)
    have.update(new)


async def main():
    """hd_online.py [config.json] [--new-password <name>]"""
    global log_file
    config, args = {}, sys.argv[1:]
    forgot = args.pop() if args[-2:-1] == ["--new-password"] else None
    if forgot:
        args.pop()
    if args:
        try:
            with open(args[0], encoding="utf-8-sig") as f:
                config = json.load(f)
        except (OSError, ValueError) as error:
            sys.exit("%s cannot be read: %s" % (args[0], error))
        unknown = set(config) - set(DEFAULTS)
        if unknown:
            sys.exit("unknown settings: %s" % ", ".join(sorted(unknown)))
    config = dict(DEFAULTS, **config)
    if forgot:
        return print(upkeep.new_password(config, forgot, log))
    server, stop = Server(config), asyncio.Event()
    try:
        await server.start()
    except OSError as error:
        sys.exit("The server cannot start. Is it running already, or is one of its ports in use? %s" % error)
    if config["logFile"]:
        log_file = upkeep.LogFile(config["logFile"])
        log("Happy Dungeons online server on %s port %d, started" % (config["listen"], config["port"]))
    log("saves are in %s" % os.path.abspath(config["saves"]))          # started in another folder, the server would begin with nothing: here one sees it
    if config["backups"]:
        server.again.append(asyncio.get_running_loop().create_task(upkeep.Backups(server, config["backups"], log).run()))
    try:                                          # how a service is stopped
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:                   # Windows
        pass
    try:
        await stop.wait()
    finally:                                      # Ctrl+C too
        await server.stop()
        log("server stopped")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
