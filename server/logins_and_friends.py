"""shadPS4 logins (name and password), and who is friends with whom. One JSON file of this server; nobody else writes it.

{"logins": {xuidBase: {"name", "salt", "hash"}}, "friends": [[a, b]], "requests": [[from, to]], "blocks": [[who, whom]], "dropped": [[a, b]],
"files": {xuidBase: secret}}        the account files given out here, for the PS4 patch of players with a login

Everybody is known by their xuidBase, with a login or with a Happy Dungeons account file or with both: then the PS4 and shadPS4
are the same player, with the same friends and Happy Jewels. Passwords are kept as scrypt hashes only.
The friends list of the website (data/friends.json) counts too. It is only read: who removes such a friend here is noted in "dropped"."""
import hashlib
import hmac
import json
import os
import re
import secrets

NAME = re.compile(r"[A-Za-z0-9_-]{3,16}")                    # what shadPS4 takes for an online ID
LEAST_PASSWORD, MOST_PASSWORD = 8, 100
OWN = 9 << 48 | 1 << 47                                      # numbers of players without an account file: above every number the website gives (9 << 48 and small)
MOST_FRIENDS = 100


def scrambled(password, salt):
    """slow on purpose (about 50 ms): call it in a thread"""
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=1 << 14, r=8, p=1, dklen=32).hex()


class Store:
    def __init__(self, path, accounts, website, log):
        """accounts: hd_online.Accounts; website: a function that says where the website's friends.json lies"""
        self.path, self.accounts, self.website, self.log = path, accounts, website, log
        self.all = {"logins": {}, "friends": [], "requests": [], "blocks": [], "dropped": [], "files": {}}
        accounts.own = self.file_account
        if os.path.exists(path):                              # a file that cannot be read stops the server: starting with nothing would wipe all logins
            with open(path, encoding="utf-8") as f:
                self.all.update(json.load(f))
        self.version = 0
        self.names_at, self.names, self.bases = None, {}, {}
        self.lists, self.lists_stamp = {}, None

    def save(self, **new):
        """False = it could not be written, and nothing has changed"""
        old, self.all = self.all, dict(self.all, **new)
        temp = self.path + ".tmp"
        try:
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(self.all, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
        except OSError as error:
            self.log("logins and friends not saved: %s" % type(error).__name__)
            self.all = old
            return False
        self.version += 1
        return True

    # ---- names
    def known(self):
        """names of everybody, unique whatever the case. Who has no login gets one made from their gamertag."""
        self.accounts.get("0")                                # reads the player list again when it has changed
        at = (self.version, self.accounts.stamp)
        if at != self.names_at:
            self.names = {b: r["name"] for b, r in self.all["logins"].items()}
            self.bases = {n.lower(): b for b, n in self.names.items()}
            for base, r in sorted(self.accounts.players.items()):
                if base in self.names or not r.get("secret"):
                    continue
                plain = (re.sub("[^A-Za-z0-9_-]+", "_", str(r.get("gamertag") or "Player")).strip("_") or "Player").ljust(3, "_")[:16]
                name, digits = plain, 4
                while name.lower() in self.bases:
                    name, digits = plain[:15 - digits] + "-" + base[-digits:], digits + 1
                self.names[base], self.bases[name.lower()] = name, base
            self.names_at = at
        return self.names

    def name(self, base):
        return self.known().get(base, "Player")

    def find(self, name):
        self.known()
        return self.bases.get(name.lower())

    def by_name_or_number(self, text):
        return text if text in self.known() else self.find(text)

    # ---- logins
    def check(self, name, password):
        """the player's number, or None. An unknown name costs the same time as a wrong password. In a thread."""
        base = next((b for b, r in self.all["logins"].items() if r["name"].lower() == name.lower()), None)
        r = self.all["logins"].get(base) or {"salt": "00" * 16, "hash": "-"}
        right = hmac.compare_digest(scrambled(password[:MOST_PASSWORD], r["salt"]), r["hash"])
        return base if right else None

    def free(self, name, base=None):
        """may this name be a login (of this player)? A name shown for somebody else is taken as well."""
        return self.find(name) in (None, base)

    def give(self, name, salt, scrambled_password, base=None):
        """makes a login, for a player who has an account already (base) or for a new one; a new one for the same player replaces the old. Their number or None"""
        if base is None:
            while base is None or base in self.all["logins"]:
                base = str(OWN | secrets.randbelow(1 << 45) << 2)      # each player owns four numbers, as on the website
        logins = dict(self.all["logins"], **{base: {"name": name, "salt": salt, "hash": scrambled_password}})
        return base if self.save(logins=logins) else None

    def delete(self, base):
        """ends this player's login and the account file given out with it. Who is not on the website's list either has no friends any more; False: it could not be written"""
        new = {k: {b: v for b, v in self.all[k].items() if b != base} for k in ("logins", "files")}
        if base not in self.accounts.players:
            new.update({k: [p for p in self.all[k] if base not in p] for k in ("friends", "requests", "blocks", "dropped")})
        return self.save(**new)

    # ---- account files for the PS4
    def file_account(self, base):
        """what hd_online.Accounts says about a player who is not in the website's list: as an entry of that list, or None"""
        secret, login = self.all["files"].get(base), self.all["logins"].get(base)
        return {"gamertag": login["name"], "secret": secret} if secret and login else None

    def account_file(self, base, new=False):
        """the account file of a player with a login: always the same one, until a new one is asked for; then patches made with the old one no longer sign in. None: it could not be written"""
        if base not in self.all["logins"]:
            return None
        if (new or base not in self.all["files"]) and not self.save(files=dict(self.all["files"], **{base: secrets.token_hex(32)})):
            return None
        return dict(self.file_account(base), xuidBase=base)

    # ---- friends
    def website_friends(self, base):
        """The website's friends list data/friends.json: {XUID: [XUIDs]}. Each player owns xuidBase .. xuidBase + 3."""
        path = self.website()
        try:
            st = os.stat(path)
            if (st.st_mtime_ns, st.st_size) != self.lists_stamp:
                with open(path, encoding="utf-8") as f:
                    self.lists = {str(k): [str(x) for x in v] for k, v in json.load(f).items() if isinstance(v, list)}
                self.lists_stamp = (st.st_mtime_ns, st.st_size)
        except (OSError, ValueError, AttributeError):
            pass
        out = []
        for own in range(4):
            for x in self.lists.get(str(int(base) + own), []):
                f = next((str(int(x) - k) for k in (1, 0, 2, 3) if x.isdigit() and self.accounts.get(int(x) - k)), None)
                if f and f != base and f not in out:
                    out.append(f)
        return out

    def friends_of(self, base):
        out = [f for f in self.website_friends(base) if sorted((base, f)) not in self.all["dropped"]]
        out += [b if a == base else a for a, b in self.all["friends"] if base in (a, b)]
        names = self.known()
        return [f for f in dict.fromkeys(out) if f in names and not self.blocked(base, f)]

    def blocked(self, a, b):
        return [a, b] in self.all["blocks"] or [b, a] in self.all["blocks"]

    def blocks_of(self, base):
        return [b for a, b in self.all["blocks"] if a == base]

    def asked_by(self, base):
        return [b for a, b in self.all["requests"] if a == base]

    def asking(self, base):
        return [a for a, b in self.all["requests"] if b == base]

    def add(self, a, b):
        """a asks b, or says yes to b: "friends", "asked", or why not"""
        if a == b:
            return "yourself"
        if self.blocked(a, b):
            return "blocked"
        if b in self.friends_of(a):
            return "already"
        requests = [r for r in self.all["requests"] if r not in ([a, b], [b, a])]
        if [b, a] not in self.all["requests"]:
            if len(self.asked_by(a)) >= MOST_FRIENDS or len(self.asking(b)) >= MOST_FRIENDS:
                return "full"
            return "asked" if self.save(requests=requests + [[a, b]]) else "not saved"
        pair = sorted((a, b))
        if len(self.friends_of(a)) >= MOST_FRIENDS or len(self.friends_of(b)) >= MOST_FRIENDS:
            return "full"
        return "friends" if self.save(requests=requests, friends=[p for p in self.all["friends"] if p != pair] + [pair],
                                      dropped=[p for p in self.all["dropped"] if p != pair]) else "not saved"

    def without(self, a, b):
        """what stays when a and b have nothing to do with each other any more"""
        pair = sorted((a, b))
        dropped = [p for p in self.all["dropped"] if p != pair]
        if b in self.website_friends(a) or a in self.website_friends(b):
            dropped.append(pair)
        return {"friends": [p for p in self.all["friends"] if p != pair], "dropped": dropped,
                "requests": [r for r in self.all["requests"] if r not in ([a, b], [b, a])]}

    def remove(self, a, b):
        """ends a friendship, takes a request back or turns one down; "removed", or why not"""
        if not (b in self.friends_of(a) or a in self.friends_of(b) or b in self.asked_by(a) or b in self.asking(a)):
            return "nothing"
        return "removed" if self.save(**self.without(a, b)) else "not saved"

    def block(self, a, b):
        if a == b:
            return "yourself"
        if len(self.blocks_of(a)) >= MOST_FRIENDS:
            return "full"
        return "blocked now" if self.save(blocks=[x for x in self.all["blocks"] if x != [a, b]] + [[a, b]], **self.without(a, b)) else "not saved"

    def unblock(self, a, b):
        if [a, b] not in self.all["blocks"]:
            return "nothing"
        return "removed" if self.save(blocks=[x for x in self.all["blocks"] if x != [a, b]]) else "not saved"
