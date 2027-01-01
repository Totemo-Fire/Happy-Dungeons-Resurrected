"""The players' saves, kept by this server.

The game keeps a save in five places: 1 says which of the others is the newest, 2 to 5 take turns. One file here holds all five of one player, <account>_<guest>.json: guest 0 is the
account's own player, others are further players on the same console (their console user number). Every change raises its number ("rev"); a device tells which number its own copy has:
  the same        its change is taken
  another one     another device has played meanwhile: the newer save counts, the other one is kept as a backup, <account>_<guest>.<time>.old.json
  before a choice the player has said since which save counts ("chosen": the number it got): what such a device has is only a backup, however new it is. It gets the chosen one at its next title screen
  0               the device never had this player's save, so what it has is only a backup, however new it is: a new player made while the server was away must not replace a real one
A file is written completely before anybody is told that something changed. One that cannot be read is left alone: the player goes on with the copy on the device."""
import glob
import json
import os
import re
import secrets
import time
import zlib

PLACES = 5
MOST = 512 * 1024                 # bytes in one place; 27 KB is the biggest seen
GUESTS = 3                        # a console has four players at most
BACKUPS = 10                      # of each player
TAKEN, OLDER, SEND_ALL, NOT_NOW = 0, 1, 2, 3
NOTHING = [b""] * PLACES


def write(path, value):
    with open(path + ".tmp", "w", encoding="ascii") as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


class Saves:
    def __init__(self, folder, log, now=time.time):
        self.folder, self.log, self.now = folder, log, now
        os.makedirs(folder, exist_ok=True)
        mine = os.path.join(folder, "server.json")
        if not os.path.exists(mine):
            if glob.glob(os.path.join(glob.escape(folder), "*_*.json")):
                raise ValueError("%s has saves but no server.json: put it back from your backup" % folder)
            write(mine, {"id": secrets.randbelow((1 << 24) - 1) + 1})
        with open(mine, encoding="ascii") as f:
            self.id = json.load(f)["id"]       # devices keep the saves of different servers apart by it
        if type(self.id) is not int or not 0 < self.id < 1 << 24:
            raise ValueError("%s: broken number" % mine)

    def path(self, base, guest):
        assert re.fullmatch("[0-9]+", base)
        return os.path.join(self.folder, "%s_%d.json" % (base, guest))

    def read(self, base, guest):
        """(number, time, five places), None = not to be used now"""
        try:
            with open(self.path(base, guest), encoding="ascii") as f:
                s = json.load(f)
            places = [p.encode("latin-1") for p in s["places"]]
            if type(s["rev"]) is not int or s["rev"] < 1 or len(places) != PLACES:
                raise ValueError("shape")
            return s["rev"], float(s["time"]), places
        except FileNotFoundError:
            others = [p for p in glob.glob(os.path.join(glob.escape(self.folder), base + "_*.json")) if re.search(r"_[1-9][0-9]*\.json$", p)]
            return None if guest and len(others) >= GUESTS else (0, 0.0, list(NOTHING))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.log("the save %s_%d cannot be read (%s): put back a backup of this file" % (base, guest, type(error).__name__))
            return None

    def has(self, base, guest=0):
        """is there a file of this player? Cheap: the friends page asks every few seconds"""
        return os.path.exists(self.path(base, guest))

    def guests(self, base):
        found = (re.fullmatch(base + r"_([0-9]+)\.json", n) for n in os.listdir(self.folder))
        return sorted(int(m[1]) for m in found if m)

    def chosen(self, base, guest):
        """the number of the save that the player has chosen last, 0 = never"""
        try:
            with open(self.path(base, guest), encoding="ascii") as f:
                n = json.load(f).get("chosen", 0)
            return n if type(n) is int else 0
        except (OSError, ValueError, AttributeError):
            return 0

    def store(self, path, rev, when, places, chosen=0):
        write(path, {"rev": rev, "time": when, "places": [p.decode("latin-1") for p in places], **({"chosen": chosen} if chosen else {})})

    def back_up(self, base, guest, rev, when, places):
        if not any(places):
            return
        start, at = self.path(base, guest)[:-5], os.path.getmtime
        for name, (_, old) in self.backups(base, guest).items():
            if old == places:                           # it is kept already: it only counts as the newest again
                return os.utime("%s.%s.old.json" % (start, name))
        stamp, n = time.strftime("%Y%m%d-%H%M%S", time.gmtime(when)), 0
        while os.path.exists("%s.%s-%d.old.json" % (start, stamp, n)):
            n += 1
        self.store("%s.%s-%d.old.json" % (start, stamp, n), max(rev, 1), when, places)
        old = sorted(glob.glob(glob.escape(start) + ".*.old.json"), key=at)
        for p in old[:-BACKUPS]:
            os.remove(p)

    def backups(self, base, guest):
        """{name: (when it was played, five places)}, the last played first. One that cannot be read is left out"""
        start, out = self.path(base, guest)[:-5], {}
        for p in glob.glob(glob.escape(start) + ".*.old.json"):
            try:
                with open(p, encoding="ascii") as f:
                    s = json.load(f)
                places = [x.encode("latin-1") for x in s["places"]]
                if len(places) == PLACES:
                    out[p[len(start) + 1:-len(".old.json")]] = float(s["time"]), places
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        return dict(sorted(out.items(), key=lambda x: -x[1][0]))

    def commit(self, base, guest, rev, age, given):
        """(answer, number). given: {place 0 to 4: bytes}, b"" = deleted; age: seconds since the device's last change"""
        have = self.read(base, guest)
        if have is None:
            return NOT_NOW, 0
        mine, when, places = have
        if rev != mine and len(given) != PLACES:
            return SEND_ALL, mine
        new = [given.get(i, places[i]) for i in range(PLACES)]
        if new == places and mine:                      # it was taken already, only the answer got lost
            return TAKEN, mine
        changed, chosen = self.now() - age, self.chosen(base, guest)
        try:
            if rev != mine and mine:
                if rev < chosen:
                    self.back_up(base, guest, rev, changed, new)
                    self.log("the save %s_%d of a device from before the player's choice is kept as a backup" % (base, guest))
                    return OLDER, mine
                if not rev or changed < when:
                    self.back_up(base, guest, rev, changed, new)
                    self.log("the save %s_%d has gone on elsewhere: the older one is kept as a backup" % (base, guest))
                    return OLDER, mine
                self.back_up(base, guest, mine, when, places)
                self.log("the save %s_%d has gone on elsewhere: the newer one counts, the older one is kept as a backup" % (base, guest))
            elif not any(new):                          # the player deletes the save
                self.back_up(base, guest, mine, when, places)
            mine = max(mine, rev) + 1
            self.store(self.path(base, guest), mine, changed, new, chosen)
            return TAKEN, mine
        except OSError as error:
            self.log("a save could not be written: %s" % type(error).__name__)
            return NOT_NOW, 0

    def make_final(self, base, guest):
        """the save that is here now was chosen by the player"""
        rev, when, places = self.read(base, guest)
        self.store(self.path(base, guest), rev, when, places, rev)

    def replace(self, base, guest, places, when, choice=False):
        """Another save, last changed at this time, counts from now on; the one that was here becomes a backup. False = nothing has changed.
        choice: somebody has decided it, so no device that has not seen this save yet can replace it, also not with a newer one"""
        have = self.read(base, guest)
        if have is None:
            return False
        mine, then, old = have
        try:
            self.back_up(base, guest, mine, then, old)
            self.store(self.path(base, guest), mine + 1, when, places, mine + 1 if choice else self.chosen(base, guest))
            return True
        except OSError as error:
            self.log("a save could not be written: %s" % type(error).__name__)
            return False


def crc(data):
    return zlib.crc32(data)
