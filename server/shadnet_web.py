"""What shadPS4 and its games ask over HTTP (shadnetWebPort), with the token of the sign-in: players' profiles, friends lists, who plays what.
Sessions and messages between players are in shadnet_sessions.py, the game's one-time key and the way a request comes in are in shadnet.py.

Players are named by online ID or number. Happy Dungeons gives its players numbers of its own (hd_online.account_id): they are understood too, and
who asks with such a number is answered with such numbers, so the game finds the players of its lobby again."""
import base64
import json
import re
import time
import urllib.parse

REGION, LANGUAGE, PLATFORM = "us", "en", "PS4"
BAD_QUERY, NEEDS_QUERY, NOT_YOURS, NO_USER, BAD_BODY, NEEDS_BODY, BAD_BODY_PART, BAD_PATH = 2105601, 2105605, 2105358, 2105356, 2105728, 2105734, 2105730, 2105604
NO_FRIEND, NOT_THERE, BODY_BROKEN, HOW_MANY = 2107904, 2113549, 2113920, 2113923
STATUS = {200: "200 OK", 201: "201 Created", 204: "204 No Content", 400: "400 Bad Request", 401: "401 Unauthorized", 403: "403 Forbidden", 404: "404 Not Found",
          413: "413 Payload Too Large", 429: "429 Too Many Requests", 500: "500 Internal Server Error"}
NOTHING = 204, "", b""
MOST_STATUS, MOST_GAME_DATA = 1024, 1024


class WebNo(Exception):
    """This cannot be done: the HTTP status, Sony's number for the reason, and words."""

    def __init__(self, status, code, why):
        super().__init__(why)
        self.status, self.code, self.why = status, code, why

    def answer(self):
        return self.status, "application/json", json.dumps({"error": {"code": self.code, "message": self.why}}).encode()


def found(body, status=200):
    return status, "application/json", json.dumps(body).encode()


def named(who):
    """a name as games know it from a PS4: 16 letters at most"""
    return base64.b64encode((who + "@").encode()).decode()


class Asked:
    """One request of a signed-in player."""

    def __init__(self, net, p, method, target, head, body):
        self.net, self.p, self.method, self.head, self.body = net, p, method, head, body
        path, _, query = target.partition("?")
        self.path = [urllib.parse.unquote(x)[:200] for x in path.strip("/").split("/")]
        self.query = {}
        for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True, max_num_fields=50):
            self.query.setdefault(k, v)
        self.game = False                         # asked with a number of Happy Dungeons

    # ---- what was asked
    def who(self, text):
        """the player's number in our lists, or None"""
        text = str(text)
        if text.lower() == "me":
            return self.p.base
        if text.isascii() and text.isdigit() and int(text) >> 48 == 0x4845:
            self.game = True
        return self.net.known(text)

    def somebody(self, text, code=NO_USER):
        base = self.who(text)
        if not base:
            raise WebNo(404, code, "User not found (user: '%s')" % text)
        return base

    def own(self, text, code=NOT_YOURS):
        """the path names a player, and it has to be the one who asks"""
        if self.who(text) != self.p.base:
            raise WebNo(403, code, "Access denied by resource ownership")

    def list(self, name):
        return [x.strip() for x in self.query.get(name, "").split(",") if x.strip()]

    def fields(self):
        """(the fields that are asked for, whether the usual ones are)"""
        given = self.list("fields") or ["@default"]
        return given, "@default" in given

    def whole(self, name, usual, least, most):
        try:
            return min(max(int(self.query.get(name, usual)), least), most)
        except ValueError:
            return usual

    def json(self, code=BAD_BODY, body=None, kind=dict):
        try:
            got = json.loads((self.body if body is None else body).decode("utf-8-sig").rstrip("\0 \t\r\n"))
        except (ValueError, RecursionError):
            got = None
        if not isinstance(got, kind):
            raise WebNo(400, code, "Invalid body")
        return got

    def parts(self):
        """the parts of a multipart body, by their Content-Description; None when it is not one"""
        kind = self.head.get("content-type", "")
        mark = next((v.strip().strip('"') for k, _, v in (x.strip().partition("=") for x in kind.split(";")[1:]) if k.strip().lower() == "boundary"), "")
        if not mark:
            return None
        out = {}
        for part in (b"\r\n" + self.body).split(b"\r\n--" + mark.encode("latin-1"))[1:]:
            if part[:2] == b"--" or len(out) > 8:
                break
            head, _, data = part.partition(b"\r\n\r\n")
            name = next((v.strip() for k, _, v in (row.partition(":") for row in head.decode("latin-1").split("\r\n")) if k.strip().lower() == "content-description"), "")
            out[name] = data
        return out

    # ---- how players are named in the answer
    def number(self, base):
        return str(self.net.game_number(base)) if self.game else base

    def user(self, base):
        return {"onlineId": self.net.store.name(base), "accountId": self.number(base)}


class Pages:
    def __init__(self, net, more=()):
        """more: the addresses of the other files, as in `routes`"""
        self.net = net
        user = r"v1/users/([^/]+)/"
        routes = [
            ("GET", user + "profile", self.profile), ("GET", "v1/profiles", self.profiles), ("POST", user + "griefReport", self.report),
            ("GET", user + "profile/personalDetail/isAvailable", self.detail_there), ("GET", "v1/friendOnlineIdLists", self.friends_by_number),
            ("GET", user + "friendList", self.friend_list), ("GET", user + "friends", self.friend_numbers), ("GET", user + "blocks", self.block_numbers),
            ("GET", user + "(blockList|blockingUsers)", self.block_list), ("GET", user + "verifiedAccountsByTitle", self.verified),
            ("GET", "v3/users/([^/]+)/communication/restriction/status", self.restricted),
            ("POST", "v2/accounts/map/(onlineId2accountId|accountId2onlineId)", self.map_all), ("GET", "v2/accounts/map/onlineId2accountId/([^/]+)", self.map_one),
            ("GET", user + "presence", self.presence), ("PUT", user + "presence/(inGamePresence|gameStatus|gameData)", self.set_presence),
            ("DELETE", user + "presence/(gameStatus|gameData)", self.drop_presence),
            ("GET", user + "entitlements", self.purchases), ("GET|PUT", user + "entitlements/[^/]+", self.purchase),
            ("GET", user + "container", self.shop), ("GET", user + "container/.+", self.goods), *more]
        self.routes = [(methods.split("|"), re.compile(path), do) for methods, path, do in routes]

    def answer(self, a):
        """(status, kind, body)"""
        path = "/".join(a.path)
        try:
            for methods, pattern, do in self.routes:
                m = pattern.fullmatch(path)
                if m and a.method in methods:
                    return do(a, *m.groups())
            raise WebNo(404, 4, "not on this server")
        except WebNo as no:
            return no.answer()

    # ---- profiles
    def relation(self, a, base):
        me, s = a.p.base, self.net.store
        if base == me:
            return "me"
        mine = s.friends_of(me)
        for word, them in (("blocked", s.blocks_of(me)), ("friend", mine), ("requesting friend", s.asked_by(me)), ("requested friend", s.asking(me))):
            if base in them:
                return word
        return "friend of friends" if set(mine) & set(s.friends_of(base)) else "no relationship"

    def one(self, a, base):
        fields, usual = a.fields()
        want = lambda *names: any(n in fields for n in names)  # noqa: E731
        out, name = {}, self.net.store.name(base)
        if usual or want("user"):
            out["user"] = a.user(base)
        for field, value in (("region", REGION), ("npId", named(name)), ("aboutMe", ""), ("languagesUsed", [LANGUAGE])):
            if usual or want(field):
                out[field] = value
        if want("personalDetail", "personalDetail.displayName") and base == a.p.base:
            out["personalDetail"] = {"displayName": name}
        if want("isOfficiallyVerified"):
            out["isOfficiallyVerified"] = False
        if want("relation"):
            out["relation"] = self.relation(a, base)
        if want("presence") and (base == a.p.base or base in self.net.store.friends_of(a.p.base)):
            out["presence"] = {"primaryInfo": self.doing(a, base, False)}
        return out

    def profile(self, a, who):
        return found(self.one(a, a.somebody(who)))

    def profiles(self, a):
        name = "accountIds" if "accountIds" in a.query else "onlineId"
        asked = a.list(name)
        if name not in a.query:
            raise WebNo(400, NEEDS_QUERY, "'accountIds' or 'onlineId' parameter required in query string")
        if not 1 <= len(asked) <= 50:
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: '%s')" % name)
        all_ = [self.one(a, b) for b in dict.fromkeys(a.who(x) for x in asked) if b]
        return found({"profiles": all_, "size": len(all_)})

    def detail_there(self, a, who):
        a.own(who)
        return found({})

    def report(self, a, who):
        base = a.somebody(who)
        if base == a.p.base:
            raise WebNo(400, BAD_PATH, "A grief report must be about another user")
        items = a.json().get("items")
        if not isinstance(items, list) or not items:
            raise WebNo(400, NEEDS_BODY, "'items' parameter required in body")
        if not all(isinstance(x, str) and x in ("onlineId", "name", "picture", "aboutMe") for x in items):
            raise WebNo(400, BAD_BODY_PART, "Invalid parameter in body (parameter: 'items')")
        self.net.log("%s reports %s: %s" % (a.p.name, self.net.store.name(base), ", ".join(sorted(set(items)))))
        return NOTHING

    # ---- friends and blocks
    def page(self, a, all_, usual, most):
        first, count = a.whole("offset", 0, 0, 1 << 31), a.whole("limit", usual, 0, most)
        return all_[first:first + count], first, count

    def sorted(self, a, all_):
        if a.query.get("sort") == "onlineId":
            all_ = sorted(all_, key=lambda b: self.net.store.name(b).lower(), reverse=a.query.get("direction") == "desc")
        return all_

    def friends_by_number(self, a):
        asked = a.list("accountIds")
        if "accountIds" not in a.query:
            raise WebNo(400, NEEDS_QUERY, "'accountIds' parameter required in query string")
        if not 1 <= len(asked) <= 10:
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: 'accountIds')")
        out = []
        for base in [b for b in map(a.who, asked) if b]:
            friends = self.net.store.friends_of(base)
            shown = [a.user(f) for f in friends] if base == a.p.base or a.p.base in friends else []
            out.append({"user": a.user(base), "friendOnlineIdList": shown, "friendOnlineIdLists": shown})
        return found({"friendOnlineIdLists": out})

    def friend_list(self, a, who):
        a.own(who)
        if a.query.get("friendStatus") != "friend":
            raise WebNo(400, BAD_QUERY if "friendStatus" in a.query else NEEDS_QUERY, "Invalid parameter in query string (parameter: 'friendStatus')")
        kind, sort = a.query.get("presenceType", ""), a.query.get("sort", "")
        if kind not in ("", "primary", "platform", "incontext"):
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: 'presenceType')")
        if sort.startswith("onlineStatus") and not kind:
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: 'sort')")
        fields, usual = a.fields()
        all_, online = self.net.store.friends_of(a.p.base), lambda b: self.net.online(b)
        if kind and a.query.get("filter") == "online":
            all_ = [b for b in all_ if online(b)]
        elif kind and a.query.get("filter") == "incontext":
            all_ = [b for b in all_ if self.together(a, b)]
        down = a.query.get("direction") == "desc"
        if sort in ("onlineId", "onlineStatus+onlineId", "onlineStatus onlineId"):
            all_.sort(key=lambda b: self.net.store.name(b).lower(), reverse=down)
        if sort.startswith("onlineStatus"):
            all_.sort(key=lambda b: not online(b), reverse=down)
        page, first, _ = self.page(a, all_, 100, 500)
        out = []
        for b in page:
            e, user = {}, a.user(b)
            if usual or {"user", "onlineId", "accountId"} & set(fields):
                e["user"] = user
            e.update({k: v for k, v in user.items() if k in fields})
            if usual or "npId" in fields:
                e["npId"] = named(user["onlineId"])
            if usual or "region" in fields:
                e["region"] = REGION
            if {"personalDetail", "personalDetail.displayName"} & set(fields):
                e["personalDetail"] = {"displayName": user["onlineId"]}
            if "isOfficiallyVerified" in fields:
                e["isOfficiallyVerified"] = False
            if kind:
                e["presence"] = self.shown(a, b, kind, a.query.get("presenceDetail") == "true", "")
            out.append(e)
        return found({"friendList": out, "start": first, "size": len(out), "totalResults": len(all_)})

    def numbers(self, a, key, all_, usual):
        page, first, count = self.page(a, all_, usual, 2000)
        after = first + len(page)
        return found({key: [a.number(b) for b in page], "totalItemCount": len(all_), "nextOffset": after if after < len(all_) else 0, "previousOffset": max(0, first - max(1, count))})

    def friend_numbers(self, a, who):
        base = a.somebody(who, NOT_THERE)
        if a.query.get("friendStatus", "friend") != "friend":
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: 'friendStatus')")
        friends = self.net.store.friends_of(base)
        if base != a.p.base and a.p.base not in friends:
            raise WebNo(403, NO_FRIEND, "Only for friends")
        return self.numbers(a, "friends", self.sorted(a, friends), 500)

    def block_numbers(self, a, who):
        a.own(who)
        return self.numbers(a, "blockList", self.net.store.blocks_of(a.p.base), 2000)

    def block_list(self, a, who, key):
        a.own(who)
        fields, usual = a.fields()
        all_ = self.net.store.blocks_of(a.p.base)
        page, first, _ = self.page(a, all_, 2000, 2000)
        out = []
        for b in page:
            user = a.user(b)
            e = {"user": user} if usual or "user" in fields else {}
            e.update({k: v for k, v in user.items() if k in fields})
            if "npId" in fields:
                e["npId"] = named(user["onlineId"])
            out.append(e)
        return found({key: out, "start": first, "size": len(out), "totalResults": len(all_)})

    # ---- who is who
    def verified(self, a, who):
        """accounts a game may trust: nobody's here is known to belong to a company"""
        a.own(who)
        return found({"titleId": a.p.title, "totalResults": 0, "verifiedUsers": []})

    def restricted(self, a, who):
        a.own(who)
        return found({"restricted": False})

    def map_all(self, a, way):
        asked = a.json(BODY_BROKEN, kind=list)
        if not 1 <= len(asked) <= 100:
            raise WebNo(400, HOW_MANY, "Request body must list 1-100 ids")
        who = [self.net.store.find(str(x)) if way.startswith("online") else a.who(x) for x in asked]
        return found([a.user(b) for b in who if b])

    def map_one(self, a, name):
        base = self.net.store.find(name)
        if not base:
            raise WebNo(404, NOT_THERE, "The online ID has never been associated with an account (online_id: '%s')" % name)
        name = self.net.store.name(base)
        return found({"accountId": base, "onlineId": name, "npId": named(name), "isCurrent": True, **({} if "asOf" in a.query else {"isRecycled": False})})

    # ---- who plays what
    def together(self, a, base):
        """both play the same title"""
        p = self.net.sessions.get(base)
        return bool(p and p.title and p.title == a.p.title)

    def doing(self, a, base, detail, always=False):
        """what a player does now, for somebody who may know"""
        p, me = self.net.sessions.get(base), base == a.p.base
        online = self.net.online(base) or me
        out = {"onlineStatus": "online" if online else "offline"}
        if online or always:
            out["platform"] = PLATFORM
        if online and p:
            if me or self.together(a, base):      # a title's own words are for its own players
                status = next((p.game_status[x] for x in a.list("npLanguages") if x in p.game_status), p.game_status.get("", ""))
                out.update({k: v for k, v in (("gameStatus", status), ("gameData", p.game_data if detail else "")) if v})
            title = {k: v for k, v in (("npTitleId", p.title), ("titleName", p.title_name)) if v}
            if title:
                out["gameTitleInfo"] = title
        return out

    def shown(self, a, base, kind, detail, platform):
        online = self.net.online(base) or base == a.p.base
        out = {"onlineStatus": "online" if online else "offline"}
        fits = platform in ("", PLATFORM)
        if kind == "primary":
            out["primaryInfo"] = self.doing(a, base, detail)
            return out
        if detail and online:
            out["platform"] = PLATFORM
        if kind == "platform":
            out["platformInfoList"] = [self.doing(a, base, detail, True)] if fits else []
        else:
            out["incontextInfoList"] = [self.doing(a, base, True, True)] if fits and online and (base == a.p.base or self.together(a, base)) else []
        return out

    def presence(self, a, who):
        kind, platform = a.query.get("type", ""), a.query.get("platform", "")
        if not kind:
            raise WebNo(400, NEEDS_QUERY, "'type' parameter required in query string")
        if kind not in ("primary", "platform", "incontext") or platform and kind == "primary":
            raise WebNo(400, BAD_QUERY, "Invalid parameter in query string (parameter: 'type')")
        base = a.somebody(who)
        if base != a.p.base and base not in self.net.store.friends_of(a.p.base):
            raise WebNo(403, NO_FRIEND, "Only for friends")
        return found({"user": a.user(base), "npId": named(self.net.store.name(base)), "presence": self.shown(a, base, kind, a.query.get("presenceDetail") == "true", platform)})

    def tell(self, a, kind, body=b""):
        """friends who play the same title hear of it"""
        if not a.p.hidden:
            for b in self.net.store.friends_of(a.p.base):
                if self.together(a, b):
                    self.net.sessions[b].push("inGamePresence", "np:service:presence:" + kind, body, a.p.base)

    def set_presence(self, a, who, which):
        a.own(who)
        got, p = a.json(), a.p
        status, data = got.get("gameStatus"), got.get("gameData")
        for name, value, most in (("gameStatus", status, MOST_STATUS), ("gameData", data, MOST_GAME_DATA)):
            if which == name and value is None:
                raise WebNo(400, NEEDS_BODY, "'%s' parameter required in body" % name)
            if value is not None and not (isinstance(value, str) and len(value) <= most):
                raise WebNo(400, BAD_BODY_PART, "Invalid parameter in body (parameter: '%s')" % name)
        p.with_data = p.with_data or a.query.get("notificationWithData") == "true"
        if status is not None and which != "gameData":
            p.game_status = {"": status}
            others = got.get("localizedGameStatus")
            for e in others if isinstance(others, list) else ():
                if isinstance(e, dict) and isinstance(e.get("npLanguage"), str) and isinstance(e.get("gameStatus"), str) and len(p.game_status) < 40:
                    p.game_status[e["npLanguage"][:20]] = e["gameStatus"][:MOST_STATUS]
            self.tell(a, "gameStatus", json.dumps({"gameStatus": status}).encode() if p.with_data else b"")
        if data is not None and which != "gameStatus":
            p.game_data = data
            self.tell(a, "gameData", json.dumps({"gameData": data}).encode() if p.with_data else b"")
        return NOTHING

    def drop_presence(self, a, who, which):
        a.own(who)
        if which == "gameStatus":
            a.p.game_status = {}
        else:
            a.p.game_data, a.p.with_data = "", False
        self.tell(a, which)
        return NOTHING

    # ---- the shop: nothing is sold here, so nobody has bought anything
    def purchases(self, a, who):
        a.own(who, 3161956)
        return found({"entitlements": [], "size": 0, "start": a.whole("start", 0, 0, 1 << 31), "total_results": 0})

    def purchase(self, a, who):
        a.own(who, 3161956)
        raise WebNo(404, 3161955, "Entitlement not found.")

    def shop(self, a, who):
        a.own(who, 3166052)
        return found([{"age_limit": 0, "container_type": "category", "content_rating": {}, "images": [], "label": "", "links": [], "long_desc": "", "name": "", "restricted": False,
                      "size": 0, "sku_links": [], "sort": "static", "start": a.whole("start", 0, 0, 1 << 31), "total_results": 0}])

    def goods(self, a, who):
        a.own(who, 3166052)
        return found([])


def day(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))
