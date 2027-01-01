"""What keeps a server going for months: its log file, a backup every day, players it does not let in, a new password for who forgot theirs.

banned.txt      one player in a line: online ID, number or IP address; # begins a remark. Seen within seconds, without a restart: who is there has to go. A new login is a new player: name the address too.
backups/        one ZIP for every day the server runs, the last seven: logins and friends, Happy Jewels, the saves, what shadPS4's other games keep. To go back: stop the server, unpack one over these files.
server.log      what the window shows, with the date; the last 5 MB and the 5 before."""
import asyncio
import collections
import ipaddress
import os
import re
import secrets
import socket
import sqlite3
import time
import traceback
import zipfile

KEEP = 7
MOST_LOG = 5 << 20


def fault(log, where):
    """a mistake in the server itself (call it in an except): the log is where somebody will look for it"""
    log("FAULT in the server, %s. Please report it:\n%s" % (where, traceback.format_exc().rstrip()))


class News:
    """What a player has to know when something does not work, for the friends page: nobody but the owner sees the log. Since the server's start, never written to disk."""
    MOST, PLAYERS = 8, 5000

    def __init__(self):
        self.of = collections.OrderedDict()       # {base: {"shadPS4": time, "game": time, "udp": time, "said": {text: time}}}

    def one(self, base):
        mine = self.of.setdefault(str(base), {"shadPS4": 0, "game": 0, "udp": 0, "said": {}})
        self.of.move_to_end(str(base))
        while len(self.of) > self.PLAYERS:
            self.of.popitem(last=False)
        return mine

    def came(self, base, what):
        self.one(base)[what] = time.time()

    def tell(self, base, text):
        said = self.one(base)["said"]
        said.pop(text, None)                      # the same again: only the newest time
        said[text] = time.time()
        while len(said) > self.MOST:
            del said[next(iter(said))]

    def read(self, base):
        mine = self.of.get(str(base), {"shadPS4": 0, "game": 0, "udp": 0, "said": {}})
        return {"shadPS4": mine["shadPS4"], "game": mine["game"], "udp": mine["udp"], "said": [[when, text] for text, when in reversed(mine["said"].items())]}


lately = collections.deque(maxlen=300)            # the newest lines of the log, for the owners (config "owners") on the friends page


def without_addresses(line):
    """the page shows no player's IP address, not to an owner either: the page's password goes over the network openly without HTTPS"""
    return re.sub(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])|(?<![\w:])(?:[0-9a-fA-F]{0,4}:){3,7}[0-9a-fA-F]{0,4}(?![\w:])", "(address)", line)


class LogFile:
    def __init__(self, path):
        self.path, self.file = path, open(path, "a", encoding="utf-8", errors="replace")

    def write(self, line):
        try:
            if self.file.tell() > MOST_LOG:
                self.file.close()
                os.replace(self.path, self.path + ".1")
                self.file = open(self.path, "a", encoding="utf-8", errors="replace")
            self.file.write(line + "\n")
            self.file.flush()
        except (OSError, ValueError):             # the disk is full, or somebody has the file open: the game goes on
            if self.file.closed:
                try:
                    self.file = open(self.path, "a", encoding="utf-8", errors="replace")
                except OSError:
                    pass


class Banned:
    def __init__(self, server, path, log):
        self.s, self.path, self.log = server, path, log
        self.names, self.addresses, self.stamp = set(), set(), None

    def read(self):
        """True = the list has changed"""
        try:
            s = os.stat(self.path)
            stamp = s.st_mtime_ns, s.st_size
            if stamp == self.stamp:
                return False
            with open(self.path, encoding="utf-8-sig", errors="replace") as f:
                rows = {line.partition("#")[0].strip() for line in f} - {""}
        except FileNotFoundError:
            stamp, rows = None, set()
            if self.stamp is None:
                return False
        except OSError:
            return False                          # being written just now: the next look
        self.stamp, self.names, self.addresses = stamp, set(), set()
        for x in rows:
            try:
                self.addresses.add(str(ipaddress.ip_address(x)))
            except ValueError:
                self.names.add(x.lower())
        return True

    def player(self, base):
        """a name counts for the player who has it now"""
        name = self.s.accounts.players.get(base, {}).get("gamertag")          # the list may also have it as the PC version writes it, with spaces
        return bool(self.names) and not self.names.isdisjoint((base, self.s.shadnet.store.name(base).lower(), str(name).lower()))

    def address(self, address):
        return address in self.addresses

    def look(self):
        if not self.read():
            return
        self.log("%d players and %d addresses are banned (%s)" % (len(self.names), len(self.addresses), self.path))
        for p in list(self.s.players.values()):
            if self.player(p.base) or self.address(p.address):
                self.log("%s is banned" % self.s.shadnet.store.name(p.base))
                p.writer.transport.abort()
        net = self.s.shadnet
        for p in list(net.sessions.values()):
            if self.player(p.base) or self.address(p.address):
                self.log("%s is banned" % p.name)
                net.send_away(p, "This server does not let you in.")
        self.s.web.sessions = {t: v for t, v in self.s.web.sessions.items() if not self.player(v[0])}

    async def run(self):
        while True:
            try:
                self.look()
            except Exception:
                fault(self.log, "at the list of banned players")
            await asyncio.sleep(5)


class Backups:
    def __init__(self, server, folder, log):
        self.s, self.folder, self.log = server, folder, log

    async def make(self, day):
        """True = the backup of this day is made; False = it was there already"""
        c, path = self.s.config, os.path.join(self.folder, day + ".zip")
        if os.path.exists(path):
            return False
        os.makedirs(self.folder, exist_ok=True)
        temp, copy, saves = path + ".tmp", path + ".db.tmp", c["saves"]
        files = [(c[x], os.path.basename(c[x])) for x in ("logins", "jewels")] + [
            (os.path.join(saves, n), "saves/" + n) for n in sorted(os.listdir(saves)) if re.fullmatch(r"\d+_\d+\.json|server\.json|links\.json", n)]
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as z:
                for source, name in files:
                    try:                          # read here and not in the thread: on Windows a file that is open cannot be replaced, and a player's save would be refused
                        with open(source, "rb") as f:
                            data = f.read()
                    except FileNotFoundError:
                        continue
                    await asyncio.to_thread(z.writestr, name, data)
                if os.path.exists(c["shadnetData"]):
                    await asyncio.to_thread(self.copy_data, c["shadnetData"], copy)
                    await asyncio.to_thread(z.write, copy, os.path.basename(c["shadnetData"]))
            os.replace(temp, path)
        finally:
            for x in (temp, copy):
                if os.path.exists(x):
                    os.remove(x)
        for old in sorted(n for n in os.listdir(self.folder) if re.fullmatch(r"\d{4}-\d\d-\d\d\.zip", n))[:-KEEP]:
            os.remove(os.path.join(self.folder, old))
        return True

    @staticmethod
    def copy_data(path, copy):
        """a whole copy, also while the server writes"""
        a, b = sqlite3.connect(path), sqlite3.connect(copy)
        try:
            a.backup(b)
        finally:
            a.close(), b.close()

    async def run(self):
        while True:
            try:
                day = time.strftime("%Y-%m-%d")
                if await self.make(day):
                    self.log("backup made: %s" % os.path.abspath(os.path.join(self.folder, day + ".zip")))
            except Exception as error:
                self.log("NO BACKUP could be made: %s: %s" % (type(error).__name__, error))
            await asyncio.sleep(3600)


def new_password(config, name, log):
    """for the owner, while the server is off: a player has forgotten theirs. What to say"""
    import hd_online
    import logins_and_friends as lf
    with socket.socket() as s:                    # the running server has this port
        if os.name != "nt":                       # there a port stays taken for a minute after the last player; on Windows this would let two have it
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((config["listen"], config["port"]))
        except OSError:
            return "Stop the server first. It would write its own list over this change."
    store = lf.Store(config["logins"], hd_online.Accounts(config["accounts"]), lambda: config["friends"], log)
    base = next((b for b, r in store.all["logins"].items() if r["name"].lower() == name.lower()), None)
    if not base:
        return "There is nobody with a login of this name."
    name, password, salt = store.all["logins"][base]["name"], secrets.token_urlsafe(9), secrets.token_hex(16)
    if not store.give(name, salt, lf.scrambled(password, salt), base):
        return "That could not be saved."
    return "New password of %s: %s\nThe player can change it on the friends page, under the login." % (name, password)
