"""shadPS4's own network language, spoken by this server: shadPS4 (0.22.0 or newer) signs in here with the name and password of its user manager,
and its friends window, its invitations and its "signed in" are ours. Written after shadNet's description of its protocol; no code of theirs.

Two ports, as shadNet has them:
  shadnetPort (TCP)       signing in, friends, notifications. Packets: type (1 byte), command (2), whole size (4), number (8), then the body, all little endian.
  shadnetWebPort (HTTP)   what shadPS4 asks with the token of that sign-in: sending an invitation, and the game's one-time key.

The one-time key is how the game proves who it is without anything about the player in the patch: the game asks for it through the emulator
(GET /v1/users/me/happydungeons/key), then signs in to the game port as a PS4 does, with that key in place of the account's (PROTOCOL.md).

What does not concern this game (scores, trophies, files, their own matchmaking) is answered with "not supported"."""
import asyncio
import json
import secrets
import socket
import struct
import time

import logins_and_friends as lf

HEAD = struct.Struct("<BHIQ")
REQUEST, REPLY, NOTICE, SERVER_INFO = 0, 1, 2, 3
VERSION = 1
MOST = 65536
(LOGIN, TERMINATE, CREATE) = (0, 1, 2)
ADD_FRIEND, REMOVE_FRIEND, ADD_BLOCK, REMOVE_BLOCK = 8, 9, 10, 11
FEATURES, CLIENT_VERSION, GET_TOKEN, APPEAR_OFFLINE, LOOKUP = 12, 13, 39, 40, 41
OK, MALFORMED, INVALID, INVALID_INPUT, TOO_SOON, WRONG_LOGIN, ALREADY_IN = range(7)
WRONG_PASSWORD, NOT_MADE, NAME_TAKEN = 8, 10, 11
NOT_SAVED, NOT_FOUND, BLOCKED, ALREADY_FRIEND, UNSUPPORTED = 24, 26, 27, 28, 33
N_QUERY, N_NEW, N_LOST, N_STATUS, N_WEB, N_REJECTED = 5, 6, 7, 8, 17, 19
KEY_SECONDS, INVITE_SECONDS = 60, 3600
ERRORS = {"asked": OK, "friends": OK, "removed": OK, "blocked now": OK, "yourself": INVALID_INPUT, "blocked": BLOCKED, "already": ALREADY_FRIEND,
          "full": INVALID, "not saved": NOT_SAVED, "nothing": NOT_FOUND}


# ---- protobuf, the few shapes that are needed
def number(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def message(*fields):
    """fields: (number, value) in order; text, bytes, whole numbers and yes/no"""
    out = b""
    for at, v in fields:
        if isinstance(v, (str, bytes)):
            v = v.encode() if isinstance(v, str) else v
            out += number(at << 3 | 2) + number(len(v)) + v
        elif v:
            out += number(at << 3) + number(int(v))
    return out


def fields(data):
    """{number: last value}; ValueError when it is broken"""
    at, out = 0, {}

    def take():
        nonlocal at
        n = shift = 0
        while True:
            if at >= len(data) or shift > 63:
                raise ValueError("number")
            b = data[at]
            at += 1
            n |= (b & 127) << shift
            shift += 7
            if b < 128:
                return n
    while at < len(data):
        tag = take()
        kind = tag & 7
        if kind == 0:
            out[tag >> 3] = take()
            continue
        size = take() if kind == 2 else {1: 8, 5: 4}.get(kind, -1)
        if size < 0 or at + size > len(data):
            raise ValueError("field")
        out[tag >> 3] = bytes(data[at:at + size])
        at += size
    return out


def blob(data):
    return struct.pack("<I", len(data)) + data


def unblob(body):
    if len(body) < 4 or struct.unpack_from("<I", body)[0] != len(body) - 4:
        raise ValueError("size")
    return fields(body[4:])


def text(got, at):
    v = got.get(at, b"")
    if not isinstance(v, bytes) or len(v) > 200:
        raise ValueError("text")
    return v.decode("utf-8")


class Session:
    """One shadPS4 that is connected."""

    def __init__(self, net, writer):
        self.net, self.writer = net, writer
        self.address = writer.get_extra_info("peername")[0]
        self.base = self.name = self.token = None
        self.hidden = False                       # the player chose to appear offline
        self.told = {}                            # friend -> (name, online) as this shadPS4 knows it

    def send(self, kind, command, body=b"", packet=0):
        if self.writer.is_closing():
            return
        self.writer.write(HEAD.pack(kind, command, HEAD.size + len(body), packet) + body)
        if self.writer.transport.get_write_buffer_size() > 1 << 20:
            self.writer.transport.abort()

    def notice(self, kind, *what):
        self.send(NOTICE, kind, blob(message(*what)))

    def refresh(self):
        """tells what has changed among the friends since the last time"""
        s = self.net.store
        now = {f: (s.name(f), self.net.online(f)) for f in s.friends_of(self.base)}
        for f, (name, online) in self.told.items():
            if f not in now or now[f][0] != name:
                self.notice(N_LOST, (1, name))
        for f, (name, online) in now.items():
            was = self.told.get(f)
            if not was or was[0] != name:
                self.notice(N_NEW, (1, name), (2, online))
            elif was[1] != online:
                self.notice(N_STATUS, (1, name), (2, online), (3, time.time_ns()))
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

    async def start(self):
        c = self.s.config
        for port, do in ((c["shadnetPort"], self.connected), (c["shadnetWebPort"], self.web_connected)):
            if port:
                self.listeners.append(await asyncio.start_server(do, c["listen"], port, limit=MOST))
        if self.listeners:
            self.log("shadPS4 signs in on port %d, its web port is %d" % (c["shadnetPort"], c["shadnetWebPort"]))

    def stop(self):
        for x in self.listeners:
            x.close()
        for p in list(self.sessions.values()):
            p.writer.transport.abort()

    def slow_down(self, who, per_minute):
        now = time.monotonic()
        if len(self.rates) > 5000:
            self.rates = {k: v for k, v in self.rates.items() if now - v[1] < 60}
        left, at = self.rates.get(who, (per_minute, now))
        left = min(per_minute, left + (now - at) * per_minute / 60) - 1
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

    # ---- logins, also for the friends page
    async def scramble(self, password, salt):
        async with self.slow:
            return await asyncio.to_thread(lf.scrambled, password, salt)

    async def check(self, name, password):
        async with self.slow:
            return await asyncio.to_thread(self.store.check, name, password)

    async def make_login(self, name, password, base=None):
        """(number, "") or (None, why not)"""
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
        made = self.store.give(name, salt, scrambled, base)
        if not made:
            return None, "not saved"
        self.log("login %s made%s" % (name, " for an account that was there" if base else ""))
        self.refresh()
        return made, ""

    # ---- friends, also for the friends page
    def friend(self, what, base, other):
        """add, remove, block or unblock; the store's answer"""
        s = self.store
        said = getattr(s, what)(base, other)
        if said == "asked" and other in self.sessions:
            self.sessions[other].notice(N_QUERY, (1, s.name(base)))
        # a request that is taken back or turned down stays in an open friends window until shadPS4 signs in again: there is no word for it, and "lost" would say that a friend has left
        self.refresh()
        return said

    # ---- the connection of shadPS4
    async def connected(self, reader, writer):
        p = Session(self, writer)
        if self.connections >= self.s.config["maxConnections"] or self.per_address.get(p.address, 0) >= self.s.config["maxPerAddress"]:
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
                if kind != REQUEST or not HEAD.size <= size <= MOST:
                    raise ValueError("packet")
                body = await asyncio.wait_for(reader.readexactly(size - HEAD.size), 20)
                if command == TERMINATE:
                    break
                code, answer = await self.answer(p, command, body)
                p.send(REPLY, command, bytes([code]) + answer, packet)
                await asyncio.wait_for(writer.drain(), 20)
        except ValueError as error:
            why = "bad packet: %s" % error
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except (asyncio.TimeoutError, TimeoutError):
            why = "silent"
        except asyncio.CancelledError:
            why = "server stopping"
        finally:
            self.connections -= 1
            self.per_address[p.address] -= 1
            if not self.per_address[p.address]:
                del self.per_address[p.address]
            self.over(p)
            if p.base:
                self.log("shadPS4 of %s signed out (%s)" % (p.name, why))
            writer.close()

    def over(self, p):
        self.tokens.pop(p.token, None)
        if p.base and self.sessions.get(p.base) is p:
            del self.sessions[p.base]
            self.refresh()

    async def answer(self, p, command, body):
        """(error, reply)"""
        try:
            if command == LOGIN:
                return await self.login(p, unblob(body))
            if command == CREATE:
                got = unblob(body)
                if not self.s.config["newLogins"]:
                    return NOT_MADE, b""
                if self.slow_down("new " + p.address, 6):
                    return TOO_SOON, b""
                made, why = await self.make_login(text(got, 1), text(got, 2))
                return OK if made else {"name": INVALID_INPUT, "password": INVALID_INPUT, "taken": NAME_TAKEN}.get(why, NOT_MADE), b""
            if not p.base:
                return INVALID, b""
            if self.slow_down("p" + p.base, 240):
                return TOO_SOON, b""
            if command == GET_TOKEN:
                return OK, blob(message((1, p.token), (2, int(p.base)), (3, p.name)))
            if command == FEATURES:               # 1: lobbies. They are here, so shadPS4 opens the port of the players' own connections in the router (UPnP)
                return OK, blob(message((1, True)))
            if command == CLIENT_VERSION:
                return OK, b""
            if command == APPEAR_OFFLINE:
                p.hidden = bool(unblob(body).get(1))
                self.refresh()
                return OK, b""
            if command == LOOKUP:
                other = self.store.find(text(unblob(body), 1))
                return (OK, blob(message((1, int(other)), (2, self.store.name(other))))) if other else (NOT_FOUND, b"")
            if command in (ADD_FRIEND, REMOVE_FRIEND, ADD_BLOCK, REMOVE_BLOCK):
                other = self.store.find(text(unblob(body), 1))
                if not other:
                    return NOT_FOUND, b""
                what = {ADD_FRIEND: "add", REMOVE_FRIEND: "remove", ADD_BLOCK: "block", REMOVE_BLOCK: "unblock"}[command]
                return ERRORS[self.friend(what, p.base, other)], b""
        except ValueError:                        # UnicodeDecodeError is one
            return MALFORMED, b""
        return UNSUPPORTED, b""

    async def login(self, p, got):
        if p.base:
            return ALREADY_IN, b""
        name, password = text(got, 1), text(got, 2)
        if self.slow_down("in " + p.address, 20) or self.slow_down("in " + name.lower(), 20):
            return TOO_SOON, b""
        base = await self.check(name, password)
        if not base:
            return WRONG_LOGIN, b""
        old = self.sessions.pop(base, None)
        if old:                                   # the newer one counts. Without this word the older one would come back at once, and so on
            old.notice(N_REJECTED, (1, 2), (2, "This login is now used by another shadPS4."))
            self.tokens.pop(old.token, None)
            old.writer.close()
        s = self.store
        p.base, p.name, p.hidden, p.token = base, s.name(base), bool(got.get(6)), secrets.token_urlsafe(32)
        self.sessions[base], self.tokens[p.token] = p, p
        p.told = {f: (s.name(f), self.online(f)) for f in s.friends_of(base)}
        self.log("shadPS4 of %s signed in" % p.name)
        self.refresh()
        return OK, blob(message((2, int(base)), *((3, message((1, n), (2, on))) for n, on in p.told.values()),
                                *((4, s.name(b)) for b in s.asked_by(base)), *((5, s.name(b)) for b in s.asking(base)),
                                *((6, s.name(b)) for b in s.blocks_of(base))))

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
            status, body = await asyncio.wait_for(self.web(reader, writer), 15)
            writer.write(b"HTTP/1.1 %s\r\nContent-Type: %s\r\nCache-Control: no-store\r\nConnection: close\r\n%s\r\n" % (
                status.encode(), b"application/json" if body[:1] == b"{" else b"text/plain", b"" if status[:3] == "204" else b"Content-Length: %d\r\n" % len(body)) + body)
            await asyncio.wait_for(writer.drain(), 10)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, TimeoutError, ConnectionError, ValueError):
            pass
        finally:
            writer.close()

    async def web(self, reader, writer):
        no = lambda status, code, why: (status, json.dumps({"error": {"code": code, "message": why}}).encode())  # noqa: E731
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        method, path, _ = head[0].split(" ")
        given = {k.strip().lower(): v.strip() for k, _, v in (row.partition(":") for row in head[1:] if row)}
        length = given.get("content-length", "0")
        if not length.isdigit() or int(length) > MOST:
            return no("413 Payload Too Large", 1, "too big")
        body = await reader.readexactly(int(length))
        if self.slow_down("web " + writer.get_extra_info("peername")[0], 120):
            return no("429 Too Many Requests", 2, "too many requests")
        word, _, token = given.get("authorization", "").partition(" ")
        p = self.tokens.get(token) if word.lower() == "bearer" else None
        if not p:
            return no("401 Unauthorized", 3, "not signed in")
        path = path.split("?")[0]
        if method == "GET" and path == "/v1/users/me/happydungeons/key":
            key = secrets.token_bytes(32)
            self.keys[p.base] = key, time.monotonic() + KEY_SECONDS
            return "200 OK", ("%s %s" % (self.s.place(writer), key.hex())).encode()
        parts = path.split("/")
        if method == "POST" and len(parts) == 5 and parts[1:3] == ["v1", "sessions"] and parts[4] == "invitations":
            return self.invite(p, parts[3], given.get("content-type", ""), body, no)
        return no("404 Not Found", 4, "not on this server")

    def invite(self, p, session, kind, body, no):
        """an invitation from shadPS4's own window. session: HD and the lobby's number (join_a_friend.c)"""
        me = self.s.players.get(p.base)
        room = me and me.room
        if not room or session != "HD%016x" % room.id:
            return no("404 Not Found", 5, "you are not in this lobby")
        to = wanted(kind, body)
        if to is None:
            return no("400 Bad Request", 6, "broken invitation")
        friends = self.store.friends_of(p.base)
        to = [b for b in dict.fromkeys(self.store.by_name_or_number(t) for t in to) if b in friends]
        if not to:
            return no("400 Bad Request", 7, "nobody of your friends")
        now = int(time.time() * 1000)
        until = now + INVITE_SECONDS * 1000
        for b in to:
            self.s.may_come(room, b)
            if b not in self.sessions:            # on a PS4: they see it on the friends page
                continue
            number, me_, them = "002-" + secrets.token_hex(16), p.base, self.store.name(b)
            words = [("fromAccountId", me_), ("toAccountId", b), ("sessionId", session), ("invitationId", number), ("validUntil", str(until))]
            inner = json.dumps({"invitationId": number, "sessionId": session, "receivedDate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "expired": False,
                                "fromUser": {"onlineId": p.name, "accountId": me_}})
            put = lambda t: blob(t.encode())  # noqa: E731
            self.sessions[b].send(NOTICE, N_WEB, put("sessionInvitation") + struct.pack("<I", 0) + put("np:service:invitation") + put(inner) + put(p.name) + put(them)
                                  + struct.pack("<I", len(words)) + b"".join(put(k) + put(v) for k, v in words) + struct.pack("<QQ", int(me_), int(b)))
        self.log("%s invites %s to lobby %x" % (p.name, ", ".join(self.store.name(b) for b in to), room.id))
        return "204 No Content", b""


def wanted(kind, body):
    """the "to" of an invitation (multipart/mixed, the part invitation-request), at most 16 names or numbers; None = broken"""
    mark = next((v.strip().strip('"') for k, _, v in (x.strip().partition("=") for x in kind.split(";")[1:]) if k.lower() == "boundary"), "")
    if not mark:
        return None
    for part in body.split(b"--" + mark.encode("latin-1")):
        head, _, data = part.partition(b"\r\n\r\n")
        if b"invitation-request" in head:
            try:
                to = json.loads(data)["to"]
                return [str(t)[:40] for t in to[:16]] if isinstance(to, list) else None
            except (ValueError, KeyError, TypeError, RecursionError):
                return None
    return None
