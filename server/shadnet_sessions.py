"""Sessions, invitations to them, and the messages with data that a game's players send each other (HTTP, shadnet_web.py), for the other games of
our players. A session is what shadPS4 shows as "join": it lives in memory and ends with its last member, as do the invitations to it.
Messages with data are kept in the SQLite file of shadnet_storage.py until they run out or 90 days have passed.

Happy Dungeons' own lobbies are named HD<number>: shadnet.py makes their invitations; they are only listed here."""
import json
import secrets
import time
import urllib.parse

from shadnet_web import HOW_MANY, NOT_THERE, NOTHING, PLATFORM, BODY_BROKEN, WebNo, day, found

NOT_ALLOWED, FULL, ONLY_CREATOR, ONLY_MEMBERS, ELSEWHERE = 2114560, 2114561, 2114562, 2114563, 2114565
TOO_BIG, BAD_PART, NEEDS_PART, USED_UP = 2113539, 2113922, 2113926, 2115584
MOST_IMAGE, MOST_DATA, MOST_CHANGING = 160 << 10, 1 << 20, 1 << 10
MOST_MINE, MOST_SESSIONS, MOST_INVITATIONS, INVITATION_SECONDS = 8, 500, 50, 86400
BOUND, MIGRATES = "owner-bind", "owner-migration"
CHANGED = "np:service:session:game:%s:to:member"
TABLES = """
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, sender TEXT, made INTEGER, until INTEGER, about TEXT, data BLOB, image BLOB);
CREATE INDEX IF NOT EXISTS messages_by_sender ON messages (sender);
CREATE TABLE IF NOT EXISTS received (player TEXT, message INTEGER REFERENCES messages (id) ON DELETE CASCADE, used INTEGER, PRIMARY KEY (player, message));
"""
KEEP_DAYS = 90
MOST_TO, MOST_KEPT, MOST_WAITING = 16, 200, 200
(G_BAD, G_BIG, G_NOBODY, G_NONE, G_NOT_YOURS, G_QUERY, G_PATH, G_NEEDS_QUERY, G_HEAD, G_BODY, G_NULL, G_PART, G_HOW_MANY, G_TOGETHER, G_BLOCKED, G_NEEDS,
 G_ERROR, G_BIG_IMAGE, G_LATE, G_USED, G_URL) = (2117633, 2117635, 2117644, 2117645, 2117646, 2117889, 2117892, 2117893, 2117952, 2118016, 2118017, 2118018,
                                               2118019, 2118020, 2118021, 2118022, 2118400, 2118656, 2119680, 2119681, 2119685)


def words(v, text, most=512):
    """{language: words} from a list of {npLanguage, <text>}, or from such an object"""
    rows = [(e.get("npLanguage"), e.get(text)) for e in v if isinstance(e, dict)] if isinstance(v, list) else v.items() if isinstance(v, dict) else []
    return {k[:20]: w[:most] for k, w in list(rows)[:40] if isinstance(k, str) and isinstance(w, str)}


def string(v, most=512):
    return v[:most] if isinstance(v, str) else ""


class Member:
    def __init__(self, base, place, priority):
        self.base, self.place, self.priority, self.since = base, place, priority, time.time_ns()


class GameSession:
    def __init__(self, owner, title, r, image, data, changing):
        self.id, self.owner, self.title, self.made = "001-" + secrets.token_hex(16), owner, title, int(time.time() * 1000)
        self.kind, self.most, self.platforms = r.get("sessionType"), r.get("sessionMaxUser"), r.get("availablePlatforms")
        if self.kind not in (BOUND, MIGRATES) or type(self.most) is not int or self.most <= 0 or not isinstance(self.platforms, list) or PLATFORM not in self.platforms:
            raise WebNo(400, BAD_PART, "Invalid or missing session-request field")
        self.platforms = [str(x)[:20] for x in self.platforms[:4]]
        self.name = self.status = ""
        self.names = self.statuses = {}
        self.privacy, self.locked, self.tells = "public", False, r.get("sendNotificationFlag") is True
        self.image, self.data, self.changing, self.members = image, data, changing, []
        self.change(r)

    def change(self, r):
        for one, many in (("sessionName", "localizedSessionNames"), ("sessionStatus", "localizedSessionStatus")):
            if one in r or many in r:
                mine = {"sessionName": ("name", "names"), "sessionStatus": ("status", "statuses")}[one]
                setattr(self, mine[0], string(r.get(one)))
                setattr(self, mine[1], words(r.get(many), one))
        if r.get("sessionPrivacy") in ("public", "private"):
            self.privacy = r["sessionPrivacy"]
        if type(r.get("sessionMaxUser")) is int and r["sessionMaxUser"] > 0:
            self.most = r["sessionMaxUser"]
        if isinstance(r.get("sessionLockFlag"), bool):
            self.locked = r["sessionLockFlag"]

    def of(self, base):
        return next((m for m in self.members if m.base == base), None)


class Invitation:
    def __init__(self, session, sender, to, text, data, until):
        self.id, self.session, self.sender, self.to, self.text, self.data = "002-" + secrets.token_hex(16), session, sender, to, text[:512], data
        self.made = self.changed = time.time()
        self.until, self.used = until, False


class Sessions:
    def __init__(self, net, db):
        self.net, self.db, self.all, self.invitations = net, db, {}, {}
        db.executescript(TABLES)
        db.execute("PRAGMA foreign_keys=ON")
        self.tidied = 0
        one, user = "v1/sessions/([^/]+)", "v1/users/([^/]+)/"
        item = user + "gameCustomData/items"
        self.routes = [
            ("POST", "v1/sessions", self.create), ("GET", one, self.get), ("PUT", one, self.update), ("DELETE", one, self.end),
            ("POST", one + "/members", self.join), ("GET", one + "/members", self.members), ("DELETE", one + "/members/([^/]+)", self.leave),
            ("GET", one + "/(sessionData|changeableSessionData|sessionImage)", self.get_data), ("PUT", one + "/changeableSessionData", self.set_data),
            ("POST", one + "/invitations", self.invite), ("GET", "v1/users/@users/sessions", self.of_many), ("GET", user + "sessions", self.of_one),
            ("GET", user + "friends/sessions", self.of_friends), ("GET", user + "invitations", self.list_invitations), ("GET", user + "invitations/([^/]+)", self.get_invitation),
            ("PUT", user + "invitations/([^/]+)", self.use_invitation), ("GET", user + "invitations/([^/]+)/invitationData", self.invitation_data),
            ("POST", "v1/gameCustomData/items", self.send), ("GET", item, self.list), ("GET", item + "/@items", self.several), ("GET", item + "/([^/]+)/message", self.message),
            ("GET", item + "/([^/]+)/(gameData|thumbnail)", self.message_data), ("PUT", item + "/([^/]+)", self.use)]

    def over(self, base):
        """this player's shadPS4 is gone"""
        for s in [s for s in self.all.values() if s.of(base)]:
            self.take_out(s, base)

    def forget(self, base):
        """the player's login is deleted"""
        self.db.execute("DELETE FROM messages WHERE sender = ?", (base,))
        self.db.execute("DELETE FROM received WHERE player = ?", (base,))
        self.invitations = {i: v for i, v in self.invitations.items() if base not in (v.to, v.sender)}

    # ---- sessions
    def find(self, number):
        s = self.all.get(number)
        if not s:
            raise WebNo(404, NOT_THERE, "Session not found")
        return s

    def invited(self, number, base):
        return any(v.to == base and v.session == number and not v.used and time.time() < v.until for v in self.invitations.values())

    def sees(self, s, base):
        friends = self.net.store.friends_of(base)
        return s.privacy != "private" or s.of(base) or self.invited(s.id, base) or any(m.base in friends for m in s.members)

    def visible(self, a, number):
        s = self.find(number)
        if not self.sees(s, a.p.base):
            raise WebNo(403, NOT_ALLOWED, "Not permitted to access the session")
        return s

    def governed(self, a, number):
        s = self.find(number)
        if s.kind == BOUND and s.owner != a.p.base:
            raise WebNo(403, ONLY_CREATOR, "Only the session creator is permitted to perform this operation")
        if not s.of(a.p.base):
            raise WebNo(403, ONLY_MEMBERS, "Only session members are permitted to perform this operation")
        return s

    def tell(self, s, what, who, to):
        if s.tells:
            for b in to:
                if b in self.net.sessions:
                    self.net.sessions[b].push("sessionInvitation", CHANGED % what, b"", who, {"sessionId": s.id})

    def take_out(self, s, base):
        to = [m.base for m in s.members]
        s.members = [m for m in s.members if m.base != base]
        if not s.members or s.kind == BOUND and s.owner == base:
            self.all.pop(s.id, None)
        elif s.owner == base:
            s.owner = s.members[0].base
        self.tell(s, "remove", base, to)

    def put_in(self, s, base, place, priority):
        """one session at each place of a player"""
        for other in [x for x in self.all.values() if (m := x.of(base)) and m.place == place and x is not s]:
            self.take_out(other, base)
        s.members.append(Member(base, place, priority))

    def create(self, a):
        parts = a.parts()
        if parts is None:
            raise WebNo(400, BODY_BROKEN, "Expected multipart/mixed body with a boundary")
        if "session-request" not in parts:
            raise WebNo(400, NEEDS_PART, "Missing required multipart part")
        image, data, changing = (parts.get(x, b"") for x in ("session-image", "session-data", "changeable-session-data"))
        if len(image) > MOST_IMAGE or len(data) > MOST_DATA or len(changing) > MOST_CHANGING:
            raise WebNo(400, TOO_BIG, "Multipart part exceeds the size limit")
        r = a.json(BODY_BROKEN, parts["session-request"])
        s = GameSession(a.p.base, a.p.title, r, image, data, changing)
        place, priority = r.get("index", 0), r.get("priority", 49)
        if type(place) is not int or type(priority) is not int or not 0 <= place <= 63:
            raise WebNo(400, BAD_PART, "'index' must be in the range 0-63")
        mine = [x for x in self.all.values() if (m := x.of(a.p.base)) and m.place != place]
        if len(mine) >= MOST_MINE or len(self.all) >= MOST_SESSIONS:
            raise WebNo(403, FULL, "too many sessions")
        self.put_in(s, a.p.base, place, priority)
        self.all[s.id] = s
        self.tell(s, "join", a.p.base, [a.p.base])
        return found({"sessionId": s.id})

    def words(self, a, s):
        language = a.query.get("npLanguage", "")
        return s.names.get(language, s.name), s.statuses.get(language, s.status)

    def people(self, a, s):
        return [dict(a.user(m.base), platform=PLATFORM) for m in s.members]

    def about(self, a, s):
        name, status = self.words(a, s)
        return {"sessionPrivacy": s.privacy, "sessionMaxUser": s.most, "sessionType": s.kind, **({"sessionName": name} if name else {}), **({"sessionStatus": status} if status else {}),
                "sessionCreateTimestamp": s.made, "sessionCreator": a.user(s.owner), "availablePlatforms": s.platforms}

    def get(self, a, number):
        s, (fields, usual) = self.visible(a, number), a.fields()
        out = self.about(a, s) if usual else {}
        for field, v in (("members", self.people(a, s)), ("sessionLockFlag", s.locked), ("sendNotificationFlag", s.tells)):
            if field in fields:
                out[field] = v
        return found(out)

    def update(self, a, number):
        s, r = self.governed(a, number), a.json(BODY_BROKEN)
        was = s.privacy
        s.change(r)
        if s.privacy != was:
            self.tell(s, "update", a.p.base, [m.base for m in s.members])
        return NOTHING

    def end(self, a, number):
        del self.all[self.governed(a, number).id]
        return NOTHING

    def members(self, a, number):
        return found({"members": self.people(a, self.visible(a, number))})

    def join(self, a, number):
        place, priority = a.whole("index", 0, -1, 64), a.whole("priority", 49, 0, 1 << 31)
        if not 0 <= place <= 63:
            raise WebNo(400, BAD_PART, "'index' must be in the range 0-63")
        s = self.visible(a, number)
        m = s.of(a.p.base)
        if m:
            if m.place != place:
                raise WebNo(403, ELSEWHERE, "Session has already been joined in another index")
            m.priority, m.since = priority, time.time_ns()
            return NOTHING
        if s.locked and not self.invited(s.id, a.p.base):
            raise WebNo(403, NOT_ALLOWED, "Not permitted to access the session")
        if len(s.members) >= min(s.most, 256):
            raise WebNo(403, FULL, "The session is already full")
        self.put_in(s, a.p.base, place, priority)
        for v in self.invitations.values():
            if v.to == a.p.base and v.session == s.id and not v.used:
                v.used, v.changed = True, time.time()
        self.tell(s, "join", a.p.base, [x.base for x in s.members if x.base != a.p.base])
        return NOTHING

    def leave(self, a, number, who):
        s, base = self.all.get(number), a.who(who)
        if s and base and s.of(base):
            if a.p.base not in (base, s.owner):
                raise WebNo(403, NOT_ALLOWED, "Not permitted to access the session")
            self.take_out(s, base)
        return NOTHING

    def get_data(self, a, number, which):
        s = self.visible(a, number)
        return 200, "application/octet-stream", {"sessionData": s.data, "changeableSessionData": s.changing, "sessionImage": s.image}[which]

    def set_data(self, a, number):
        s = self.governed(a, number)
        if len(a.body) > MOST_CHANGING:
            raise WebNo(400, TOO_BIG, "changeableSessionData exceeds the size limit")
        s.changing = a.body
        return NOTHING

    # ---- whose sessions
    def of(self, a, base, all_=False):
        """the sessions somebody is in, as the asking player may see them: of the places that are asked for, or the first in importance"""
        mine = [(s, s.of(base)) for s in self.all.values() if s.of(base) and (all_ or self.sees(s, a.p.base))]
        if "index" in a.query:
            return [(s, m) for s, m in mine if str(m.place) in a.list("index")]
        return sorted(mine, key=lambda x: (x[1].priority, x[1].since))[-1:]

    def row(self, a, s, m, fields, usual):
        out = {"platform": PLATFORM, "sessionId": s.id, "sessionName": self.words(a, s)[0], "sessionCreateTimestamp": s.made, "availablePlatforms": s.platforms,
               "memberCount": len(s.members), "sessionLockFlag": s.locked, "index": m.place, "priority": m.priority}
        return {k: v for k, v in out.items() if k in fields or usual and k in ("platform", "sessionId")}

    def of_one(self, a, who):
        base, (fields, usual) = a.who(who), a.fields()
        out = [self.row(a, s, m, fields, usual) for s, m in self.of(a, base)] if base else []
        return found({"sessions": out, "start": 0, "size": len(out), "totalResults": len(out)})

    def of_many(self, a):
        asked, (fields, usual), out = a.list("accountIds"), a.fields(), []
        if not 1 <= len(asked) <= 50:
            raise WebNo(400, HOW_MANY, "'accountIds' must list 1-50 account IDs")
        for base in dict.fromkeys(map(a.who, asked)):
            rows = [self.row(a, s, m, fields, usual) for s, m in self.of(a, base)] if base else []
            if rows:
                out.append(dict(a.user(base), sessions=rows))
        return found({"users": out})

    def of_friends(self, a, who):
        friends, (fields, usual), all_ = self.net.store.friends_of(a.p.base), a.fields(), {}
        for base in friends if a.query.get("sessionApplicationType") != "party" else []:
            for s, m in self.of(a, base, True):
                all_.setdefault(s.id, (s, m))
        first, out = a.whole("offset", 0, 0, 1 << 31), []
        for s, m in list(all_.values())[first:][:a.whole("limit", 100, 0, 100)]:
            row = self.row(a, s, m, fields, usual)
            if "platform" not in fields:
                row.pop("platform", None)
            if "friends" in fields:
                row["friends"] = [dict(a.user(x.base), platform=PLATFORM) for x in s.members if x.base in friends]
            out.append(row)
        return found({"sessions": out, "start": first, "size": len(out), "totalResults": len(all_)})

    # ---- invitations
    def keep(self, v):
        """a player keeps the newest ones; one that is over goes"""
        now = time.time()
        self.invitations = {i: x for i, x in self.invitations.items() if x.until > now}
        mine = [x for x in self.invitations.values() if x.to == v.to]
        for x in mine[:max(0, len(mine) + 1 - MOST_INVITATIONS)]:
            del self.invitations[x.id]
        self.invitations[v.id] = v
        return v

    def invite(self, a, number):
        parts = a.parts()
        if parts is None:
            raise WebNo(400, BODY_BROKEN, "Expected multipart/mixed body with a boundary")
        if "invitation-request" not in parts:
            raise WebNo(400, NEEDS_PART, "Missing required invitation-request part")
        r, data = a.json(BODY_BROKEN, parts["invitation-request"]), parts.get("invitation-data")
        to = r.get("to")
        if not isinstance(to, list):
            raise WebNo(400, BAD_PART, "invitation-request 'to' must be a list")
        to = [b for b in dict.fromkeys(a.who(x) for x in to[:16] if isinstance(x, (str, int))) if b and b != a.p.base]
        if number.startswith("HD"):
            return self.net.invite(a.p, number, to, string(r.get("message")))
        s = self.find(number)
        if not s.of(a.p.base):
            raise WebNo(403, ONLY_MEMBERS, "Only session members are permitted to perform this operation")
        if data and len(data) > MOST_DATA:
            raise WebNo(400, TOO_BIG, "invitation-data exceeds the 1 MiB limit")
        to = [b for b in to if not self.net.store.blocked(a.p.base, b)]
        if not to:
            raise WebNo(400, HOW_MANY, "invitation-request 'to' must list at least one account ID")
        for b in to:
            self.net.tell_invitation(self.keep(Invitation(s.id, a.p.base, b, string(r.get("message")), data, time.time() + INVITATION_SECONDS)))
        return NOTHING

    def mine(self, a, who, number, fresh=False):
        a.own(who)
        v = self.invitations.get(number)
        if not v or v.to != a.p.base:
            raise WebNo(404, NOT_THERE, "The invitation does not exist")
        if fresh and (v.used or time.time() > v.until):
            raise WebNo(404, USED_UP, "Invitation is expired or data has been used")
        return v

    def list_invitations(self, a, who):
        a.own(who)
        fields, out = a.list("fields"), []
        for v in self.invitations.values():
            if v.to == a.p.base:
                more = {"sessionId": v.session, "receivedDate": day(v.made), "expired": time.time() > v.until, "updateDate": day(v.changed), "fromUser": a.user(v.sender)}
                out.append({"invitationId": v.id, "usedFlag": v.used, **{k: x for k, x in more.items() if k in fields}})
        return found({"invitations": out, "start": 0, "size": len(out), "totalResult": len(out)})

    def get_invitation(self, a, who, number):
        v, (fields, usual) = self.mine(a, who, number), a.fields()
        s, out = self.all.get(v.session), {}
        if usual:
            out = {"receivedDate": day(v.made), "expired": time.time() > v.until, "usedFlag": v.used, "message": v.text, "availablePlatforms": s.platforms if s else [PLATFORM],
                   "fromUser": a.user(v.sender)}
        if {"session", "session.sessionLockFlag"} & set(fields) and s:
            out["session"] = dict(self.about(a, s), sessionId=s.id, **({"sessionLockFlag": s.locked} if "session.sessionLockFlag" in fields else {}),
                                  **({"members": self.people(a, s)} if "members" in fields else {}))
        return found(out)

    def use_invitation(self, a, who, number):
        v = self.mine(a, who, number, True)
        if a.json(BODY_BROKEN).get("usedFlag") is not True:
            raise WebNo(400, BAD_PART, "usedFlag must be true")
        v.used, v.changed = True, time.time()
        return NOTHING

    def invitation_data(self, a, who, number):
        v = self.mine(a, who, number, True)
        s = self.all.get(v.session)
        if v.data is None and not s:
            raise WebNo(404, NOT_THERE, "The linked session does not exist")
        return 200, "application/octet-stream", v.data if v.data is not None else s.data or s.changing

    # ---- messages with data ("game custom data")
    def tidy(self):
        now = int(time.time())
        if now - self.tidied > 3600:
            self.tidied = now
            self.db.execute("DELETE FROM messages WHERE made < ? OR until IS NOT NULL AND until < ?", (now - KEEP_DAYS * 86400, now - 7 * 86400))

    def text(self, r, name, most, needed=True):
        v = r.get(name)
        if v is None and not needed:
            return ""
        if not isinstance(v, str):
            raise WebNo(400, G_NEEDS, "'%s' parameter required in body" % name)
        if len(v) > most or needed and not v:
            raise WebNo(400, G_PART, "Invalid parameter in body (parameter: '%s')" % name)
        return v

    def send(self, a):
        parts = a.parts()
        if parts is None:
            raise WebNo(400, G_HEAD, "Invalid header (header: 'Content-Type')")
        if "message" not in parts:
            raise WebNo(400, G_NEEDS, "'message' parameter required in body")
        r, data, image = a.json(G_BODY, parts["message"]), parts.get("game-data-binary-0"), parts.get("game-data-thumbnail-0")
        if "toAccountIds" not in r:
            raise WebNo(400, G_NEEDS, "'toAccountIds' parameter required in body")
        if not isinstance(r["toAccountIds"], list) or not 1 <= len(r["toAccountIds"]) <= MOST_TO:
            raise WebNo(400, G_NULL if r["toAccountIds"] is None else G_HOW_MANY, "Invalid number of elements (parameter: 'toAccountIds')")
        to = list(dict.fromkeys(a.somebody(x, G_NOBODY) for x in r["toAccountIds"]))
        for b in to:
            if self.net.store.blocked(a.p.base, b):
                raise WebNo(403, G_BLOCKED, "Blocked user exists (user: '%s')" % self.net.store.name(b))
        item = r.get("item")
        detail = item.get("gameDataDetail") if isinstance(item, dict) else None
        if not isinstance(detail, dict):
            raise WebNo(400, G_NEEDS, "'item' and 'gameDataDetail' parameters required in body")
        about = {"message": self.text(item, "message", 512, False), "name": self.text(detail, "dataName", 128), "description": self.text(detail, "dataDescription", 512),
                 "names": words(detail.get("localizedDataNames"), "dataName", 128), "descriptions": words(detail.get("localizedDataDescriptions"), "dataDescription", 512)}
        minutes, platforms = detail.get("expireMinutes"), detail.get("availablePlatforms")
        if type(minutes) is not int or not 0 <= minutes <= 0x7FFFFFFF:
            raise WebNo(400, G_NEEDS if minutes is None else G_PART, "Invalid parameter in body (parameter: 'expireMinutes')")
        if not isinstance(platforms, list) or PLATFORM not in platforms or set(map(str, platforms)) - {"PS4", "PSVITA"}:
            raise WebNo(400, G_NEEDS if platforms is None else G_PART, "Invalid parameter in body (parameter: 'availablePlatforms')")
        about["platforms"] = list(dict.fromkeys(platforms))
        attached = item.get("attachmentDetail") or {}
        kind = str(attached.get("type", "gameData")).lower() if isinstance(attached, dict) else ""
        if kind not in ("url", "gamedata"):
            raise WebNo(400, G_PART, "Invalid parameter in body (parameter: 'attachmentDetail.type')")
        if kind == "url":
            url = self.text(attached, "value", 1024)
            try:
                scheme = urllib.parse.urlsplit(url).scheme if url.isascii() else ""
            except ValueError:                    # http://[x
                scheme = ""
            if scheme not in ("http", "https"):
                raise WebNo(400, G_PART, "Invalid parameter in body (parameter: 'attachmentDetail.value')")
            about["url"], data, with_id = url, None, attached.get("withItemId") is True
        else:
            if "value" in attached or "withItemId" in attached:
                raise WebNo(400, G_TOGETHER, "Invalid parameter combination in body (parameters: 'attachmentDetail.type', 'attachmentDetail.value')")
            if not data:
                raise WebNo(400, G_NEEDS, "'game-data-binary-0' parameter required in body")
            if len(data) > MOST_DATA:
                raise WebNo(400, G_BIG, "Too large body")
            with_id = False
        if not image:
            raise WebNo(400, G_NEEDS, "'game-data-thumbnail-0' parameter required in body")
        if len(image) > MOST_IMAGE:
            raise WebNo(400, G_BIG_IMAGE, "Too large image data")
        self.tidy()
        now = int(time.time())
        # a player who sends much loses the oldest, and nobody's box holds more than MOST_WAITING
        self.db.execute("DELETE FROM messages WHERE id IN (SELECT id FROM messages WHERE sender = ? ORDER BY id DESC LIMIT -1 OFFSET ?)", (a.p.base, MOST_KEPT - 1))
        number = self.db.execute("INSERT INTO messages (title, sender, made, until, about, data, image) VALUES (?,?,?,?,?,?,?)",
                                 (a.p.title, a.p.base, now, now + minutes * 60 if minutes else None, json.dumps(about), data, image)).lastrowid
        if with_id:
            about["url"] += ("&" if "?" in about["url"] else "?") + "itemId=%d" % number
            self.db.execute("UPDATE messages SET about = ? WHERE id = ?", (json.dumps(about), number))
        for b in to:
            self.db.execute("INSERT INTO received VALUES (?,?,0)", (b, number))
            self.db.execute("DELETE FROM received WHERE player = ? AND message IN (SELECT message FROM received WHERE player = ? ORDER BY message DESC LIMIT -1 OFFSET ?)", (b, b, MOST_WAITING))
            other = self.net.sessions.get(b)
            if other and other.title in ("", a.p.title):
                other.push("gameCustomData", "np:service:gameCustomData", b"", a.p.base, {"fromAccountId": a.p.base, "toAccountId": b})
        return NOTHING

    def box(self, a, who, number=None):
        """this player's messages for the title they play, the newest first; or one of them"""
        a.own(who, G_NOT_YOURS)
        rows = self.db.execute("SELECT id, sender, made, until, about, used FROM messages JOIN received ON message = id WHERE player = ? AND title = ? %s ORDER BY id DESC"
                               % ("AND id = ?" if number is not None else ""), (a.p.base, a.p.title, *([number] if number is not None else []))).fetchall()
        return [(i, sender, made, until, json.loads(about), bool(used)) for i, sender, made, until, about, used in rows]

    def found(self, a, who, number, usable=False):
        if not (number.isascii() and number.isdigit()) or not 0 < int(number) < 1 << 62:
            raise WebNo(400, G_PATH, "Invalid parameter in URL (parameter: 'itemId')")
        row = (self.box(a, who, int(number)) or [None])[0]
        if not row:
            raise WebNo(404, G_NONE, "Resource not found (itemId='%s')" % number)
        if usable:
            if "url" in row[4]:
                raise WebNo(400, G_URL, "Failed to update flag(type=\"url\")")
            if row[3] and time.time() > row[3]:
                raise WebNo(403, G_LATE, "Expired game custom data")
            if row[5]:
                raise WebNo(403, G_USED, "Already used game custom data")
        return row

    def shape(self, a, row, whole, known, usual):
        """one message with the fields that are asked for"""
        fields = set()
        for f in a.list("fields") or ["@default"]:
            if f != "@default" and f not in known:
                raise WebNo(400, G_QUERY, "Invalid parameter in query string (parameter: 'fields')")
            fields |= usual if f == "@default" else {f}
        number, sender, made, until, about, used = row
        language, url = a.query.get("npLanguage", ""), about.get("url")
        detail = {"availablePlatforms": about["platforms"], **({"expiredDate": day(until)} if until else {})}
        if whole:
            detail.update(dataName=about["names"].get(language, about["name"]), dataDescription=about["descriptions"].get(language, about["description"]))
        out = {"itemId": number, "fromUser": a.user(sender), "receivedDate": day(made), "dataUsedFlag": used and not url, "gameDataDetail": detail, "message": about["message"],
               "attachmentDetail": {"type": "url" if url else "gameData", **({"value": url} if url and not (until and time.time() > until) else {})}}
        return {k: v for k, v in out.items() if k in fields}

    def list(self, a, who):
        try:
            first, count = int(a.query.get("offset", 0)), int(a.query.get("limit", 100))
        except ValueError:
            first = count = -1
        if first < 0 or not 1 <= count <= 100:
            raise WebNo(400, G_QUERY, "Invalid parameter in query string (parameter: 'limit')")
        all_ = self.box(a, who)
        out = [self.shape(a, x, False, {"itemId", "fromUser", "receivedDate", "attachmentDetail", "dataUsedFlag", "gameDataDetail"}, {"itemId", "receivedDate", "dataUsedFlag"})
               for x in all_[first:first + count]]
        return found({"items": out, "size": len(out), "start": first, "totalResults": len(all_)})

    def whole(self, a, row):
        usual = {"itemId", "fromUser", "receivedDate", "dataUsedFlag"}
        return self.shape(a, row, True, usual | {"message", "gameDataDetail", "attachmentDetail"}, usual)

    def several(self, a, who):
        asked = a.list("itemIds")
        if not 1 <= len(asked) <= 20 or not all(x.isascii() and x.isdigit() for x in asked):
            raise WebNo(400, G_QUERY if asked else G_NEEDS_QUERY, "Invalid parameter in query string (parameter: 'itemIds')")
        return found({"items": [self.whole(a, x) for x in self.box(a, who) if str(x[0]) in asked]})

    def message(self, a, who, number):
        return found({"item": self.whole(a, self.found(a, who, number))})

    def message_data(self, a, who, number, which):
        row = self.found(a, who, number)
        if which == "gameData":
            if "url" in row[4]:
                raise WebNo(404, G_NONE, "Resource not found (itemId='%s')" % number)
            self.found(a, who, number, True)
        data = self.db.execute("SELECT %s FROM messages WHERE id = ?" % ("data" if which == "gameData" else "image"), (row[0],)).fetchone()[0]
        kind = "application/octet-stream" if which == "gameData" else "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
        return 200, kind, data

    def use(self, a, who, number):
        r = a.json(G_BODY)
        if r.get("dataUsedFlag") is not True:
            raise WebNo(400, G_PART if "dataUsedFlag" in r else G_NEEDS, "Invalid parameter in body (parameter: 'dataUsedFlag')")
        row = self.found(a, who, number, True)
        self.db.execute("UPDATE received SET used = 1 WHERE player = ? AND message = ?", (a.p.base, row[0]))
        return NOTHING
