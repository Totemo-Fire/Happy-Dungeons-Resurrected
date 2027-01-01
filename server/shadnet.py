"""shadPS4's own network language, spoken by this server: shadPS4 (0.22.0 or newer) signs in here with the name and password of its user manager,
and its friends window, its invitations and its "signed in" are ours. Written after shadNet's description of its protocol; no code of theirs.

Two ports, as shadNet has them:
  shadnetPort (TCP)       signing in, friends, notifications. Packets: type (1 byte), command (2), whole size (4), number (8), then the body, all little endian.
  shadnetPort + 1 (UDP)   where an emulator is reached from outside (shadnet_rooms.py).
  shadnetWebPort (HTTP)   what shadPS4 asks with the token of that sign-in: players' profiles, invitations, and the game's one-time key. Without it
                          shadPS4 shows "signed in" and the game stays offline.

The one-time key is how the game proves who it is without anything about the player in the patch: the game asks for it through the emulator
(GET /v1/users/me/happydungeons/key), then signs in to the game port as a PS4 does, with that key in place of the account's (PROTOCOL.md).

shadPS4 knows one such server at a time, for all its games. So what the other games ask is answered as well: shadnet_messages.py (the packets'
shapes), shadnet_storage.py (score boards, cloud storage, trophies), shadnet_rooms.py (their matchmaking), shadnet_web.py and shadnet_sessions.py
(profiles, friends, sessions, messages), shadnet_codes.py (codes for a maker's own server)."""
import asyncio
import json
import secrets
import socket
import sqlite3
import struct
import time

import logins_and_friends as lf
import upkeep
from shadnet_codes import CODE_SECONDS, Codes
from shadnet_messages import blob, read, unblob, write
from shadnet_rooms import No, Rooms
from shadnet_sessions import Invitation, Sessions
from shadnet_storage import Storage
from shadnet_web import NOTHING, STATUS, Asked, Pages, WebNo

HEAD = struct.Struct("<BHIQ")
REQUEST, REPLY, NOTICE, SERVER_INFO = 0, 1, 2, 3
VERSION = 1
MOST_UNKNOWN, MOST = 65536, 8 << 20               # the largest packet or web body, of somebody unknown and of a player
(LOGIN, TERMINATE, CREATE, DELETE) = range(4)
ADD_FRIEND, REMOVE_FRIEND, ADD_BLOCK, REMOVE_BLOCK = 8, 9, 10, 11
FEATURES, CLIENT_VERSION, GET_TOKEN, APPEAR_OFFLINE, LOOKUP, GET_CODE = 12, 13, 39, 40, 41, 42
OK, MALFORMED, INVALID, INVALID_INPUT, TOO_SOON, WRONG_LOGIN, ALREADY_IN = range(7)
WRONG_PASSWORD, NOT_MADE, NAME_TAKEN = 8, 10, 11
NOT_SAVED, NOT_FOUND, BLOCKED, ALREADY_FRIEND, UNSUPPORTED = 24, 26, 27, 28, 33
GAME, WAIT_FOR_GAME = "CUSA09120", 180             # Happy Dungeons, and the seconds after which a game that has not asked for its key is worth a line
N_QUERY, N_NEW, N_LOST, N_STATUS, N_WEB, N_REJECTED = 5, 6, 7, 8, 17, 19
KEY_SECONDS, INVITE_SECONDS = 60, 3600
ERRORS = {"asked": OK, "friends": OK, "removed": OK, "blocked now": OK, "yourself": INVALID_INPUT, "blocked": BLOCKED, "already": ALREADY_FRIEND,
          "full": INVALID, "not saved": NOT_SAVED, "nothing": NOT_FOUND}


class Session:
    """One shadPS4 that is connected."""

    def __init__(self, net, writer):
        self.net, self.writer = net, writer
        self.address = writer.get_extra_info("peername")[0]
        self.base = self.name = self.token = None
        self.hidden = False                       # the player chose to appear offline
        self.title = self.title_name = ""         # the game that runs
        self.game_status, self.game_data, self.with_data = {}, "", False        # what the game says about it: {language: words}, "" = the usual ones
        self.context, self.room = 0, None         # shadnet_rooms.py
        self.key_asked = False
        self.told = {}                            # friend -> (name, online) as this shadPS4 knows it

    def send(self, kind, command, body=b"", packet=0):
        if self.writer.is_closing():
            return
        self.writer.write(HEAD.pack(kind, command, HEAD.size + len(body), packet) + body)
        if self.writer.transport.get_write_buffer_size() > 16 << 20:
            self.writer.transport.abort()

    def notice(self, kind, shape, **what):
        self.send_notice(kind, write(shape, **what))

    def send_notice(self, kind, body):
        self.send(NOTICE, kind, blob(body))

    def push(self, service, kind, body, sender=None, words=None):
        """a notice for the game itself: the emulator hands it to who asked for this kind"""
        put = lambda t: blob(t if isinstance(t, bytes) else t.encode())  # noqa: E731
        name = self.net.store.name(sender) if sender else ""
        if service == "sessionInvitation":
            words = {"fromAccountId": sender, "fromPlatform": "PS4", "toAccountId": self.base, **words}
        words = words or {}
        self.send(NOTICE, N_WEB, put(service) + struct.pack("<I", 0) + put(kind) + put(body) + put(name) + put(self.name) + struct.pack("<I", len(words))
                  + b"".join(put(k) + put(v) for k, v in words.items()) + struct.pack("<QQ", int(sender or 0), int(self.base)))

    def friend_changed(self, name, base, event):
        words = {"trigger": json.dumps({"friend": name, "event": event}), "additionalTrigger": json.dumps({"friendAccountId": base, "event": event})}
        self.push("", "np:service:friendlist:friend", b"", None, words)

    def refresh(self):
        """tells what has changed among the friends since the last time"""
        s = self.net.store
        now = {f: (s.name(f), self.net.online(f)) for f in s.friends_of(self.base)}
        for f, (name, online) in self.told.items():
            if f not in now or now[f][0] != name:
                self.notice(N_LOST, "Name", name=name)
                self.friend_changed(name, f, "remove")
        for f, (name, online) in now.items():
            was = self.told.get(f)
            if not was or was[0] != name:
                self.notice(N_NEW, "Status", name=name, online=online)
                self.friend_changed(name, f, "add")
            elif was[1] != online:
                self.notice(N_STATUS, "Status", name=name, online=online, time=time.time_ns())
                self.push("", "np:service:presence:onlineStatus", b"", f)
        self.told = now


class ShadNet:
    def __init__(self, server, log):
        self.s, self.log = server, log
        c = server.config
        self.store = lf.Store(c["logins"], server.accounts, lambda: c["friends"], log)
        self.sessions, self.tokens = {}, {}       # by xuidBase; by the token for the web port
        self.keys = {}                            # xuidBase -> (one-time key for the game, until)
        self.rates, self.per_address, self.connections = {}, {}, 0
        self.listeners = []
        self.slow = asyncio.Semaphore(4)          # passwords checked at the same time
        self.rooms, self.codes = Rooms(self), Codes(self)
        self.storage = self.game_sessions = self.pages = None      # from start to stop

    async def start(self):
        c = self.s.config
        if c["shadnetPort"] or c["shadnetWebPort"]:
            self.storage = Storage(self, c, self.log)
            self.game_sessions = Sessions(self, self.storage.db)
            self.pages = Pages(self, self.game_sessions.routes)
        for port, do in ((c["shadnetPort"], self.connected), (c["shadnetWebPort"], self.web_connected)):
            if port:
                self.listeners.append(await asyncio.start_server(do, c["listen"], port, limit=MOST_UNKNOWN))
        if self.listeners:
            self.log("shadPS4 signs in on port %d, its web port is %d" % (c["shadnetPort"], c["shadnetWebPort"]))
        if c["shadnetPort"]:
            try:
                await asyncio.get_running_loop().create_datagram_endpoint(lambda: self.rooms, (c["listen"], c["shadnetPort"] + 1))
            except OSError as error:              # only other games need it
                self.log("UDP port %d cannot be used (%s): other games' players will not find each other" % (c["shadnetPort"] + 1, error.strerror or error))

    def stop(self):
        for x in self.listeners:
            x.close()
        for p in list(self.sessions.values()):
            p.writer.transport.abort()
        if self.rooms.udp:
            self.rooms.udp.close()
        if self.storage:
            self.storage.close()
            self.storage = None

    def say(self, key, *what):
        """a line for the log, the same one once in ten minutes"""
        if not self.slow_down("say " + key, 0.1):
            self.log(*what)

    def slow_down(self, who, per_minute):
        now = time.monotonic()
        if len(self.rates) > 5000:
            self.rates = {k: v for k, v in self.rates.items() if now - v[1] < 600}
        most = max(per_minute, 1)
        left, at = self.rates.get(who, (most, now))
        left = min(most, left + (now - at) * per_minute / 60) - 1
        self.rates[who] = (max(left, -1), now)
        return left < 0

    # ---- who is there
    def online(self, base):
        p = self.sessions.get(base)
        return bool(p or base in self.s.players) and not (p and p.hidden)

    def refresh(self):
        """after everything that can change what somebody's friends list shows"""
        for p in list(self.sessions.values()):
            p.refresh()

    def known(self, who):
        """the player of a number or an online ID, or None. Numbers: our own ones, and those Happy Dungeons gives its players (hd_online.account_id)"""
        who = str(who)
        base = self.store.by_name_or_number(who)
        if base or not (who.isascii() and who.isdigit()):
            return base
        kind, low = int(who) >> 48, int(who) & (1 << 48) - 1
        if kind == 0x4845:
            base = str(9 << 48 | low)
            return base if base in self.store.known() else None
        if kind == 0x4846:                        # a further player at somebody's console: who signed in there
            return next((m.player.base for room in self.s.rooms.values() for m in room.members if m.account == int(who)), None)

    def game_number(self, base):
        return self.s.game_number(base)

    # ---- logins, also for the friends page
    async def scramble(self, password, salt):
        async with self.slow:
            return await asyncio.to_thread(lf.scrambled, password, salt)

    async def check(self, name, password):
        async with self.slow:
            return await asyncio.to_thread(self.store.check, name, password)

    async def make_login(self, name, password, base=None, keep=None):
        """(number, "") or (None, why not). keep: the friends page's own sign-in, when a player changes name or password there"""
        if not lf.NAME.fullmatch(name):
            return None, "name"
        if not lf.LEAST_PASSWORD <= len(password) <= lf.MOST_PASSWORD:
            return None, "password"
        if not self.store.free(name, base):
            return None, "taken"
        salt = secrets.token_hex(16)
        scrambled = await self.scramble(password, salt)
        if not self.store.free(name, base):       # somebody else was faster
            return None, "taken"
        again = base in self.store.all["logins"]
        made = self.store.give(name, salt, scrambled, base)
        if not made:
            return None, "not saved"
        if again:                                 # perhaps because somebody else knows the old password
            self.end_sign_ins(base, keep)
        self.log("login %s made%s" % (name, " for an account that was there" if base else ""))
        self.refresh()
        return made, ""

    def send_away(self, p, why):
        """ends this shadPS4's sign-in; it does not come back by itself"""
        p.notice(N_REJECTED, "Rejected", reason=2, why=why)
        self.over(p)
        p.writer.close()

    def end_sign_ins(self, base, keep=None, file=False):
        """Everybody who got in with the old password (file: or the old account file) has to sign in again; the page that asked for it stays."""
        web, p, game = self.s.web, self.sessions.get(base), self.s.players.get(base)
        web.sessions = {t: v for t, v in web.sessions.items() if v[0] != base or t == keep}
        if p and not file:
            self.send_away(p, "The password of this login has changed.")
        if not file:
            self.keys.pop(base, None)
            self.codes.forget(base)
        if game and file and not game.by_login:
            game.writer.transport.abort()

    # ---- friends, also for the friends page
    def friend(self, what, base, other):
        """add, remove, block or unblock; the store's answer"""
        s = self.store
        said = getattr(s, what)(base, other)
        if said == "asked" and other in self.sessions:
            self.sessions[other].notice(N_QUERY, "Query", name=s.name(base))
            self.sessions[other].push("", "np:service:friendlist:friend", b"")
        # a request that is taken back or turned down stays in an open friends window until shadPS4 signs in again: there is no word for it, and "lost" would say that a friend has left
        self.refresh()
        return said

    # ---- the connection of shadPS4
    async def connected(self, reader, writer):
        p = Session(self, writer)
        if self.connections >= self.s.config["maxConnections"] or self.per_address.get(p.address, 0) >= self.s.config["maxPerAddress"]:
            self.say("full " + p.address, "shadPS4 at %s turned away: too many connections (maxConnections, maxPerAddress)" % p.address)
            return writer.transport.abort()
        if self.s.banned.address(p.address):
            return writer.transport.abort()
        self.connections += 1
        self.per_address[p.address] = self.per_address.get(p.address, 0) + 1
        sock = writer.get_extra_info("socket")
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)        # shadPS4 says nothing for hours: a dead one has to be noticed
        for name, seconds in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 15), ("TCP_KEEPCNT", 4)):
            if hasattr(socket, name):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), seconds)
        why = "left"
        try:
            p.send(SERVER_INFO, 0, struct.pack("<I", VERSION))
            while True:                           # who is not signed in within half a minute has to come again
                kind, command, size, packet = HEAD.unpack(await asyncio.wait_for(reader.readexactly(HEAD.size), None if p.base else 30))
                if kind != REQUEST or not HEAD.size <= size <= (MOST if p.base else MOST_UNKNOWN):
                    raise ValueError("packet")
                body = await asyncio.wait_for(reader.readexactly(size - HEAD.size), 20 if size < MOST_UNKNOWN else 120)
                if command == TERMINATE:
                    break
                code, answer = await self.answer(p, command, body)
                p.send(REPLY, command, bytes([code]) + answer, packet)
                await asyncio.wait_for(writer.drain(), 120)
        except ValueError as error:
            why = "bad packet: %s" % error
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except (asyncio.TimeoutError, TimeoutError):
            why = "silent"
        except asyncio.CancelledError:
            why = "server stopping"
        except Exception:
            why = "a fault in the server"
            upkeep.fault(self.log, "in shadPS4's connection of %s" % (p.name or p.address))
        finally:
            self.connections -= 1
            self.per_address[p.address] -= 1
            if not self.per_address[p.address]:
                del self.per_address[p.address]
            self.over(p)
            if p.base:
                self.log("shadPS4 of %s signed out (%s)" % (p.name, why))
            writer.close()

    def leave(self, p):
        """this shadPS4 is no longer signed in"""
        self.tokens.pop(p.token, None)
        if not p.base or self.sessions.get(p.base) is not p:
            return False
        del self.sessions[p.base]
        self.rooms.over(p)
        if self.storage:                          # not while the server stops
            self.game_sessions.over(p.base)
        return True

    def over(self, p):
        if self.leave(p):
            self.refresh()

    async def answer(self, p, command, body):
        """(error, reply)"""
        try:
            if command == LOGIN:
                return await self.login(p, read("Login", unblob(body)))
            if command == CREATE:
                got = read("NewLogin", unblob(body))
                if not self.s.config["newLogins"]:
                    return NOT_MADE, b""
                if self.slow_down("new " + p.address, 6):
                    return TOO_SOON, b""
                made, why = await self.make_login(got.name, got.password)
                return OK if made else {"name": INVALID_INPUT, "password": INVALID_INPUT, "taken": NAME_TAKEN}.get(why, NOT_MADE), b""
            if not p.base or self.sessions.get(p.base) is not p:
                return INVALID, b""
            if self.slow_down("p" + p.base, 900):
                self.say("fast " + p.base, "shadPS4 of %s asks too much at once" % p.name)
                return TOO_SOON, b""
            if command in self.rooms.commands:
                return OK, self.rooms.answer(p, command, body)
            if command in (30, 32) or command in self.storage.commands:
                return OK, self.storage.answer(p, command, body)
            if command == GET_TOKEN:
                return OK, blob(write("Token", token=p.token, number=int(p.base), name=p.name))
            if command == FEATURES:               # with lobbies shadPS4 also opens the port of the players' own connections in the router (UPnP)
                return OK, blob(write("Features", lobbies=True, trophies=True))
            if command == CLIENT_VERSION:
                return OK, b""
            if command == APPEAR_OFFLINE:
                p.hidden = read("Yes", unblob(body)).yes
                self.refresh()
                return OK, b""
            if command == LOOKUP:
                other = self.store.find(read("Name", unblob(body)).name)
                return (OK, blob(write("Found", number=int(other), name=self.store.name(other)))) if other else (NOT_FOUND, b"")
            if command == GET_CODE:
                got = read("AskCode", unblob(body))
                if not 1 <= len(got.client) <= 128 or len(got.scope) > 1024:
                    return INVALID_INPUT, b""
                code = self.codes.make(p.base, got.client, got.scope)
                return (OK, blob(write("Code", code=code, seconds=CODE_SECONDS))) if code else (TOO_SOON, b"")
            if command in (ADD_FRIEND, REMOVE_FRIEND, ADD_BLOCK, REMOVE_BLOCK):
                other = self.known(read("Name", unblob(body)).name)
                if not other:
                    return NOT_FOUND, b""
                what = {ADD_FRIEND: "add", REMOVE_FRIEND: "remove", ADD_BLOCK: "block", REMOVE_BLOCK: "unblock"}[command]
                return ERRORS[self.friend(what, p.base, other)], b""
            if command == DELETE:
                return await self.delete(p, body), b""
        except No as no:
            return no.code, b""
        except (ValueError, OverflowError):       # Broken and UnicodeDecodeError are some; a number that SQLite cannot hold
            return MALFORMED, b""
        return UNSUPPORTED, b""

    async def delete(self, p, body):
        """a player ends their own login: name and password, each with a 0 behind it. Saves and Happy Jewels stay in their files"""
        name, password, rest = body.split(b"\0")
        if rest or self.slow_down("in " + p.address, 20):
            return MALFORMED if rest else TOO_SOON
        base = await self.check(name.decode("utf-8"), password.decode("utf-8"))
        if base != p.base:
            return WRONG_PASSWORD
        if not self.store.delete(base):
            return NOT_SAVED
        self.storage.forget(base), self.game_sessions.forget(base), self.codes.forget(base)
        self.log("login %s deleted by its player" % p.name)
        self.end_sign_ins(base, file=True)
        self.over(p)
        asyncio.get_running_loop().call_later(1, p.writer.close)
        return OK

    async def login(self, p, got):
        if p.base:
            return ALREADY_IN, b""
        name, password = got.name, got.password
        if max(len(name), len(password)) > 200:
            return MALFORMED, b""
        if self.slow_down("in " + p.address, 20):          # not by name: then anybody could keep a player out with wrong passwords
            self.say("in " + p.address, "shadPS4 at %s tries to sign in too often" % p.address)
            return TOO_SOON, b""
        base = await self.check(name, password)
        if not base:
            self.log("shadPS4 at %s refused: %s" % (p.address, "wrong password for %s" % self.store.name(self.store.find(name)) if self.store.find(name) else "there is no such login"))
            if self.store.find(name):
                self.s.news.tell(self.store.find(name), "shadPS4 tried to sign in with a wrong password. Type it again in shadPS4's user manager, or choose a new one here.")
            return WRONG_LOGIN, b""
        if self.s.banned.player(base):
            self.say("banned " + base, "shadPS4 of %s at %s refused: banned" % (self.store.name(base), p.address))
            return WRONG_LOGIN, b""
        old = self.sessions.get(base)
        if old:                                   # the newer one counts. Without this word the older one would come back at once, and so on
            old.notice(N_REJECTED, "Rejected", reason=2, why="This login is now used by another shadPS4.")
            self.leave(old)
            old.writer.close()
        s = self.store
        p.base, p.name, p.hidden, p.token = base, s.name(base), got.hidden, secrets.token_urlsafe(32)
        p.title, p.title_name = "".join(c for c in got.title if c.isalnum() or c in "_-")[:20], got.title_name[:128]
        self.sessions[base], self.tokens[p.token] = p, p
        self.s.news.came(base, "shadPS4")
        p.told = {f: (s.name(f), self.online(f)) for f in s.friends_of(base)}
        self.log("shadPS4 of %s signed in%s" % (p.name, ", plays %s" % p.title if p.title else ""))
        if p.title == GAME:
            asyncio.get_running_loop().call_later(WAIT_FOR_GAME, self.where_is_the_game, p)
        self.refresh()
        return OK, blob(write("LoginReply", number=int(base), friends=[write("Friend", name=n, online=on) for n, on in p.told.values()],
                              asked=map(s.name, s.asked_by(base)), asking=map(s.name, s.asking(base)), blocked=map(s.name, s.blocks_of(base))))

    def where_is_the_game(self, p):
        """shadPS4 is signed in and its game is not: the player sees "signed in" and every search for a lobby fails"""
        if self.sessions.get(p.base) is p and not p.key_asked and p.base not in self.s.players:
            self.s.news.tell(p.base, "shadPS4 is signed in, but the game did not come online. Is the online patch on? Is \"WebAPI Server\" in shadPS4 this server with port %d?"
                             % self.s.config["shadnetWebPort"])
            self.log("%s is signed in with shadPS4, but the game has not come: it is without the online patch, or this player's \"WebAPI Server\" is not this server's port %d"
                     % (p.name, self.s.config["shadnetWebPort"]))

    # ---- the game's one-time key
    def key_of(self, base):
        """the key this player's shadPS4 was given, or None"""
        key, until = self.keys.get(base, (None, 0))
        return key if time.monotonic() < until else None

    def key_used(self, base):
        """it works once. Only its owner can use it up: a wrong proof leaves it as it is"""
        self.keys.pop(base, None)

    # ---- the web port
    async def web_connected(self, reader, writer):
        try:
            try:
                status, kind, body = await asyncio.wait_for(self.web(reader, writer), 120)
            except (EOFError, OSError, ValueError, asyncio.LimitOverrunError, asyncio.TimeoutError, TimeoutError):
                raise
            except Exception:
                upkeep.fault(self.log, "at the web port")
                status, kind, body = WebNo(500, 8, "a fault in the server").answer()
            length = "" if status == 204 else "Content-Length: %d\r\n" % len(body)
            writer.write(("HTTP/1.1 %s\r\nContent-Type: %s\r\nCache-Control: no-store\r\nConnection: close\r\n%s\r\n" % (STATUS[status], kind or "text/plain", length)).encode() + body)
            await asyncio.wait_for(writer.drain(), 120)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, TimeoutError, ConnectionError, ValueError):
            pass
        finally:
            writer.close()

    async def web(self, reader, writer):
        """(status, kind, body)"""
        if self.s.banned.address(writer.get_extra_info("peername")[0]):
            return WebNo(403, 9, "not on this server").answer()
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)).decode("latin-1").split("\r\n")
        method, target, _ = head[0].split(" ")
        given = {k.strip().lower(): v.strip() for k, _, v in (row.partition(":") for row in head[1:] if row)}
        address, length = writer.get_extra_info("peername")[0], given.get("content-length", "0")
        word, _, token = given.get("authorization", "").partition(" ")
        p = self.tokens.get(token.strip()) if word.lower() == "bearer" else None
        if not (length.isascii() and length.isdigit()) or int(length) > (MOST if p else MOST_UNKNOWN):
            return WebNo(413, 1, "too big").answer()
        if given.get("expect", "").lower() == "100-continue":
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        body = await reader.readexactly(int(length))
        if self.slow_down("web " + (p.base if p else address), 600 if p else 120):
            self.say("web " + (p.base if p else address), "%s asks the web port too much at once" % (p.name if p else address))
            return WebNo(429, 2, "too many requests").answer()
        if not p:
            code = self.codes.answer(method, target, given, body)
            if code:
                return code
            self.say("token " + address, "the web port was asked from %s by somebody who is not signed in (any more)" % address)
            return WebNo(401, 3, "not signed in").answer()
        if method == "GET" and target.partition("?")[0] == "/v1/users/me/happydungeons/key":
            key = secrets.token_bytes(32)
            p.key_asked, self.keys[p.base] = True, (key, time.monotonic() + KEY_SECONDS)
            return 200, "", ("%s %s" % (self.s.place(writer), key.hex())).encode()
        try:
            return self.pages.answer(Asked(self, p, method, target, given, body))
        except sqlite3.Error as error:
            self.log("shadPS4's games: not saved, %s" % error)
            return WebNo(500, 6, "not saved").answer()

    def invite(self, p, session, to, text):
        """an invitation to a lobby of Happy Dungeons, from shadPS4's own window. session: HD and the lobby's number (join_a_friend.c)"""
        me = self.s.players.get(p.base)
        room = me and me.room
        if not room or session != "HD%016x" % room.id:
            raise WebNo(404, 5, "you are not in this lobby")
        friends = self.store.friends_of(p.base)
        to = [b for b in to if b in friends]
        if not to:
            raise WebNo(400, 7, "nobody of your friends")
        for b in to:
            self.s.may_come(room, b)
            if b in self.sessions:                # on a PS4: they see it on the friends page
                self.tell_invitation(self.game_sessions.keep(Invitation(session, p.base, b, text, None, time.time() + INVITE_SECONDS)))
        self.log("%s invites %s to lobby %x" % (p.name, ", ".join(self.store.name(b) for b in to), room.id))
        return NOTHING

    def tell_invitation(self, v):
        p, until = self.sessions.get(v.to), str(int(v.until * 1000))
        if p:
            inner = {"invitationId": v.id, "sessionId": v.session, "receivedDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v.made)), "expired": False,
                     "fromUser": {"onlineId": self.store.name(v.sender), "accountId": v.sender}}
            p.push("sessionInvitation", "np:service:invitation", json.dumps(inner).encode(), v.sender, {"sessionId": v.session, "invitationId": v.id, "validUntil": until})
