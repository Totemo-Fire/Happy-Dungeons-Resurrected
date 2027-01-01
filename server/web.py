"""The online server's web page: friends, their lobbies, lobby codes and Join (standard library only).

A small HTTP server of its own, meant to sit behind the website's HTTPS proxy. Signing in proves the account key
the way the game does (PROTOCOL.md), so the secret and the key never cross the network, even without HTTPS. With a shadPS4 login the
password does cross it: the page belongs behind HTTPS (shadPS4 itself sends it openly, as to any shadNet server)."""
import asyncio
import hmac
import inspect
import json
import os
import re
import secrets
import time

import jewels
import sync_with_windurango
import upkeep

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_HOURS, MAX_SESSIONS, MAX_NONCES = 12, 5000, 2000
HEADERS = ("Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
           "Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
           "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'\r\nConnection: close\r\n")


class Web:
    def __init__(self, server, proof, account_key):
        self.s, self.proof, self.key = server, proof, account_key
        self.sessions, self.nonces, self.rates = {}, {}, {}
        self.net = server.shadnet
        with open(os.path.join(HERE, "web", "friends.html"), encoding="utf-8") as f, \
                open(os.path.join(HERE, "web", "sha256.js"), encoding="utf-8") as js:
            page = f.read()
            # {{jewels}}...{{/jewels}} is only in the page when players can take Happy Jewels, {{none}}...{{/none}} only when not:
            # without free packs the page does not name them at all, its source neither
            out = "none" if self.s.config["freeJewels"] else "jewels"
            page = re.sub(r"\{\{%s\}\}.*?\{\{/%s\}\}" % (out, out), "", page, flags=re.S)
            self.page = re.sub(r"\{\{/?(jewels|none)\}\}", "", page).replace("/*SHA256*/", js.read()).encode()
        self.open = 0

    async def start(self, host, port):
        self.tcp = await asyncio.start_server(self.connected, host, port, limit=16384)

    async def connected(self, reader, writer):
        self.open += 1
        try:
            if self.open <= 100:
                try:
                    status, kind, body = await asyncio.wait_for(self.handle(reader, writer), 10)
                except (EOFError, OSError, ValueError, asyncio.LimitOverrunError, asyncio.TimeoutError, TimeoutError):
                    raise
                except Exception:
                    upkeep.fault(self.net.log, "at the friends page")
                    status, kind, body = "500 Internal Server Error", "application/json", b'{"error": "That did not work. The server has written down why."}'
                writer.write(("HTTP/1.1 %s\r\nContent-Type: %s; charset=utf-8\r\nContent-Length: %d\r\n%s\r\n"
                              % (status, kind, len(body), HEADERS)).encode() + body)
                await asyncio.wait_for(writer.drain(), 10)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, TimeoutError, ConnectionError,
                ValueError):
            pass
        finally:
            self.open -= 1
            writer.close()

    async def handle(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        method, path, _ = head[0].split(" ")
        fields = {k.strip().lower(): v.strip() for k, _, v in (row.partition(":") for row in head[1:] if row)}
        path = path.split("?")[0]
        if method == "GET" and path.rstrip("/") == "":
            return "200 OK", "text/html", self.page
        length = fields.get("content-length", "0")
        if method != "POST" or not path.startswith("/api/") or not (length.isascii() and length.isdigit()) or int(length) > 2000:
            return "404 Not Found", "text/plain", b"not here"
        # behind our own proxy (a loopback connection) the visitor's address is what the proxy added last
        address = writer.get_extra_info("peername")[0]
        if address in ("127.0.0.1", "::1"):
            address = fields.get("x-forwarded-for", address).split(",")[-1].strip()[:45]
        if self.s.banned.address(address):
            return "403 Forbidden", "application/json", b'{"error": "This server does not let you in."}'
        got = self.api(path[5:], await reader.readexactly(int(length)), address)
        status, answer = await got if inspect.isawaitable(got) else got
        return status, "application/json", json.dumps(answer).encode()

    def slow_down(self, who, per_minute):
        """a token bucket per address and per session"""
        now = time.monotonic()
        if len(self.rates) > 5000:
            self.rates = {k: v for k, v in self.rates.items() if now - v[1] < 60}
        left, at = self.rates.get(who, (per_minute, now))
        left = min(per_minute, left + (now - at) * per_minute / 60) - 1
        self.rates[who] = (max(left, -1), now)
        return left < 0

    def api(self, what, body, address):
        try:
            q = json.loads(body)
            assert isinstance(q, dict) and all(isinstance(v, str) and len(v) <= 100 for v in q.values())
        except (ValueError, AssertionError, RecursionError):
            return "400 Bad Request", {"error": "That request is broken."}
        now = time.time()
        if what in ("login", "newlogin"):
            if self.slow_down("a" + address, 30) or what == "newlogin" and self.slow_down("n" + address, 6):
                return "429 Too Many Requests", {"error": "Too many tries. Wait a minute."}
            return (self.login if what == "login" else self.new_login)(q, now)
        if what in ("start", "signin"):
            if self.slow_down("a" + address, 30):
                return "429 Too Many Requests", {"error": "Too many tries. Wait a minute."}
            return (self.begin if what == "start" else self.sign_in)(q, now)
        session = self.sessions.get(q.get("token", ""))
        if not session or session[1] < now:
            return "401 Unauthorized", {"error": "Sign in again."}
        base = session[0]
        if self.slow_down("s" + base, 60):
            return "429 Too Many Requests", {"error": "Too many requests. Wait a minute."}
        if what == "state":
            return "200 OK", self.state(base)
        if what == "join":
            return self.join(base, q)
        if what == "friend":
            return self.friend(base, q)
        if what == "accountfile":
            if self.s.accounts.players.get(base):
                return "409 Conflict", {"error": "You have an account file already: the one you got on the website."}
            made = self.net.store.account_file(base, q.get("new") == "yes")
            if made and q.get("new") == "yes":    # perhaps because somebody else has the old one
                self.net.end_sign_ins(base, q["token"], file=True)
            return ("200 OK", {"file": made}) if made else ("409 Conflict", {"error": "That did not work. Try again in a minute."})
        if what == "pcsave":
            return self.pc_save(base, q)
        if what == "news":
            return self.news(base)
        if what == "earlier":
            return self.earlier(base)
        if what == "putback":
            return self.put_back(base, q)
        if what == "jewels" and self.s.config["freeJewels"]:
            return self.take_jewels(base, q)
        return "404 Not Found", {"error": "Not here."}

    def begin(self, q, now):
        self.nonces = {n: v for n, v in self.nonces.items() if v[1] > now}
        if len(self.nonces) >= MAX_NONCES:
            return "503 Service Unavailable", {"error": "The server is busy. Try again in a minute."}
        nonce = secrets.token_hex(16)
        self.nonces[nonce] = (q.get("base", ""), now + 60)
        return "200 OK", {"nonce": nonce}

    def sign_in(self, q, now):
        base, nonce = q.get("base", ""), q.get("nonce", "")
        known = self.nonces.pop(nonce, None)                       # each works once
        refused = "403 Forbidden", {"error": "The server does not know this account. Choose the newest account file."}
        if not known or known[0] != base or known[1] < now or not base.isascii() or not base.isdigit() or int(base) >= 1 << 64:
            return refused
        record = self.s.accounts.get(base)
        right = self.proof(self.key(base, record["secret"] if record else "-"), b"webpag", bytes.fromhex(nonce), bytes(16), base, 0)
        if not hmac.compare_digest(right.hex().encode(), q.get("proof", "").encode()) or not record or self.s.banned.player(base):
            return refused
        return "200 OK", {"token": self.open_session(base, now)}

    def open_session(self, base, now):
        self.sessions = {t: v for t, v in self.sessions.items() if v[1] > now}
        mine = [t for t, v in self.sessions.items() if v[0] == base]
        for t in mine[:-4] if len(self.sessions) < MAX_SESSIONS else list(self.sessions)[:100]:
            del self.sessions[t]
        token = secrets.token_urlsafe(24)
        self.sessions[token] = (base, now + SESSION_HOURS * 3600)
        return token

    # ---- shadPS4 logins
    async def login(self, q, now):
        base = await self.net.check(q.get("name", ""), q.get("password", ""))
        if base and self.s.banned.player(base):
            return "403 Forbidden", {"error": "This server does not let you in."}
        if not base:
            return "403 Forbidden", {"error": "This name and password do not belong together."}
        return "200 OK", {"token": self.open_session(base, now)}

    async def new_login(self, q, now):
        """a login for somebody new, or for the player who is signed in here already: then it is the same player on PS4 and shadPS4"""
        session = self.sessions.get(q.get("token", ""))
        base = session[0] if session and session[1] >= now else None
        if q.get("token") and not base:
            return "401 Unauthorized", {"error": "Sign in again."}
        if not base and not self.s.config["newLogins"]:
            return "403 Forbidden", {"error": "On this server only players with an account file can make a login. Sign in with that file first."}
        made, why = await self.net.make_login(q.get("name", ""), q.get("password", ""), base, q.get("token"))
        if not made:
            return "409 Conflict", {"error": {"name": "The name needs 3 to 16 letters without accents, digits, - or _.", "password": "The password needs 8 to 100 characters.",
                                              "taken": "This name is taken. Choose another one."}.get(why, "That did not work. Try again in a minute.")}
        return "200 OK", {"token": q["token"] if base else self.open_session(made, now)}

    def friend(self, base, q):
        """ask somebody, say yes or no, remove, block"""
        what, s = q.get("do", ""), self.net.store
        other = q["id"] if q.get("id") in s.known() else s.find(q.get("name", "").strip()) or s.find(re.sub("[^A-Za-z0-9_-]+", "_", q.get("name", "")).strip("_"))      # a gamertag as the lobby shows it
        if what not in ("add", "remove", "block", "unblock"):
            return "400 Bad Request", {"error": "That request is broken."}
        if not other:
            return "409 Conflict", {"error": "The server knows nobody of that name."}
        said = self.net.friend(what, base, other)
        errors = {"yourself": "That is you.", "blocked": "That is not possible with this player.", "already": "You are friends already.",
                  "full": "The list is full.", "nothing": "That was done already.", "not saved": "That did not work. Try again in a minute."}
        return ("409 Conflict", {"error": errors[said]}) if said in errors else ("200 OK", {"said": said, "name": s.name(other)})

    def lobby(self, player, version):
        room = player and player.room
        if not room:
            return None
        return {"players": len(room.members), "slots": room.max_slot,
                "free": len(room.members) < room.max_slot and (version is None or room.version == version)}

    def state(self, base):
        me = self.s.players.get(base)
        mine = self.lobby(me, None)
        if mine:
            mine["code"] = me.room.code
        friends = []
        s = self.net.store
        for f in s.friends_of(base):
            online = self.net.online(f)
            p = self.s.players.get(f) if online else None
            friends.append({"id": f, "name": s.name(f), "online": online, "lobby": self.lobby(p, me and me.version),
                            "invited": bool(p and p.room and me and me.account in p.room.invited)})
        friends.sort(key=lambda f: (not f["lobby"], not f["online"], str(f["name"]).lower()))
        people = lambda list_: [{"id": b, "name": s.name(b)} for b in list_]  # noqa: E731
        return {"name": s.name(base), "login": s.all["logins"].get(base, {}).get("name"), "shadPS4": base in self.net.sessions,
                "shadNet": {"host": self.s.config["publicAddress"], "port": self.s.config["shadnetPort"], "web": self.s.config["shadnetWebPort"]},
                "file": "website" if base in self.s.accounts.players else "here" if base in s.all["files"] else "",
                "asking": people(s.asking(base)), "asked": people(s.asked_by(base)), "blocked": people(s.blocks_of(base)), "inGame": bool(me), "lobby": mine,
                **self.s.sync.state(base), "saveHere": self.s.saves.has(base),
                "friends": friends, **({"jewels": list(self.s.jewels.purses(base).items()), "packs": jewels.PACKS} if self.s.config["freeJewels"] else {})}

    async def pc_save(self, base, q):
        """keep a player's save in step with the WinDurango server, or stop it. player: "0" = the account's own, others as in the list; user: who that is on the PC, 1 to 4"""
        player, user = q.get("player", "0"), q.get("user", "1")
        if not re.fullmatch("[0-9]{1,10}", player) or not re.fullmatch("[1-4]", user) or q.get("do") not in ("on", "off"):
            return "400 Bad Request", {"error": "That request is broken."}
        if q["do"] == "on" and base in self.s.players:             # a running game would write its own save over it
            return "409 Conflict", {"error": "Close Happy Dungeons on your PS4 or in shadPS4 first."}
        try:
            if q["do"] == "on":
                await self.s.sync.link(base, int(player), int(user), q.get("keep", ""))
            else:
                await self.s.sync.unlink(base, int(player))
        except sync_with_windurango.No as why:
            return "409 Conflict", {"error": str(why)}
        return "200 OK", {}

    def news(self, base):
        """what the server has seen of this player, and what it has refused and why; the log's newest lines for an owner"""
        login = self.net.store.all["logins"].get(base, {}).get("name")
        owner = bool(login) and login.lower() in {str(n).lower() for n in self.s.config["owners"]}
        save = self.s.saves.read(base, 0)
        return "200 OK", {**self.s.news.read(base), "save": save[1] if save and save[0] else 0, **({"log": list(map(upkeep.without_addresses, upkeep.lately))} if owner else {})}

    async def earlier(self, base):
        return "200 OK", {"players": await asyncio.to_thread(self.s.sync.earlier, base)}

    async def put_back(self, base, q):
        """an earlier save counts again. player: as in pc_save; save: its id, from earlier()"""
        if not re.fullmatch("[0-9]{1,10}", q.get("player", "0")) or not re.fullmatch("[0-9-]{1,40}", q.get("save", "")):
            return "400 Bad Request", {"error": "That request is broken."}
        try:
            await self.s.sync.put_back(base, int(q.get("player", "0")), q["save"], lambda: base in self.s.players)
        except sync_with_windurango.No as why:
            return "409 Conflict", {"error": str(why)}
        return "200 OK", {}

    def take_jewels(self, base, q):
        """a Happy Jewel pack, free: the PlayStation Store that sold them is gone"""
        pack = q.get("pack", "")
        if not (pack.isascii() and pack.isdigit()):
            return "403 Forbidden", {"error": "There is no such pack."}
        error = self.s.jewels.add(base, q.get("player", "0"), int(pack))
        return ("409 Conflict", {"error": error}) if error else ("200 OK", {"jewels": list(self.s.jewels.purses(base).items())})

    def join(self, base, q):
        no = "409 Conflict"
        me = self.s.players.get(base)
        if "friend" in q:
            p = self.s.players.get(q["friend"]) if q["friend"] in self.net.store.friends_of(base) and self.net.online(q["friend"]) else None
            room = p and p.room
        else:
            room = next((r for r in self.s.rooms.values() if r.code == q.get("code", "").upper()), None)
        if not room:
            return no, {"error": "That lobby is not open any more, or the code is wrong."}
        if not me:
            return no, {"error": "Start Happy Dungeons with your online patch first, then join."}
        if room is me.room:
            return no, {"error": "You are in this lobby already."}
        if room.version != me.version:
            return no, {"error": "That lobby uses another version of the patch. Make a new patch, both of you."}
        if room.other_data(me):
            return no, {"error": "That lobby uses other event data than your game. Both of you: go back to the title screen once, so that your games get the server's events."}
        if len(room.members) >= room.max_slot:
            return no, {"error": "That lobby is full."}
        self.s.invite(room, me)
        return "200 OK", {"lobby": room.owner.name + "'s lobby"}
