"""Keeps a player's saves in step with the WinDurango server (the Xbox version on a PC). The player switches it on, on the friends page.

The WinDurango server keeps its saves beside its player list, which our config names as "accounts": <folder>/<XUID>/slot<n>/savedata/... The account's own player is xuidBase + 1, the PC's further
players "(2)", "(3)" and "(4)" are + 2, + 3 and + 0. Both versions 01.15 write the same five places, byte for byte in the same form, and the same save version: base64(zlib(JSON)) and a 0.
When: a device asks for its save (the title screen): what the PC has saved since comes first. A device has saved: it goes to the PC. What both have changed: the newer one counts, the other one becomes a backup
in our folder (saves.py). Only files are compared: whether a game is running on the PC cannot be seen here, and such a game holds its save in memory. So the last one to save counts there too.
Happy Jewels: the save holds what came in (00008-04) and what was spent (00008-03); beside it stand, on PS4, the balance of the account (our jewels.py) and, on the PC, packs that were taken and not yet put into
the save (jewel_balances.json over there). Each side's number 00008-04 is changed on the way so that both games show the same sum.
links.json in the folder of the saves: {xuidBase: {guest: {"user": 1 to 4, "keep": "pc" or "here" (until the first time), "pc": mark of the files over there, "rev": our number, "purse", "packs": the jewels beside the save
that the other side's number has in it, "writing": true while the files over there are being changed, "waiting": true until a device has fetched what came from the PC; links from before 2 January 2027 have no such word (older)}}}."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import time
import zlib

import saves

FILES = ["slot9999/savedata/dg_new_index.txt,binary"] + ["slot%d/savedata/dg_game_data.txt,binary" % i for i in range(4)]      # places 1 to 5
FOLDER = {1: 1, 2: 2, 3: 3, 4: 0}        # the PC's player: what its XUID is above xuidBase
VERSION = 20180329                # what the game 01.15 writes. It brings older ones up to date by itself (0x7887a0); a newer one it would take as its own, whatever is in it
MOST_TEXT = 16 << 20              # a save is about 300 KB of text
INDEX = rb'"dungeon_SaveIndex"\s*:\s*\{\s*"index"\s*:\s*(-?\d{1,9})\b'
DATA = rb'"dungeon_SaveData"\s*:\s*\{\s*"version"\s*:\s*(\d{1,9})\b'
CLEARED = rb'"pg_00001-01_(\d{1,9})"\s*:\s*\{\s*"element_"\s*:\s*0*[1-9]'          # a mission (number x 65536 + difficulty) and how often it was cleared
NUMBERS = rb'"elementParamS32"\s*:\s*\{'
CAME, SPENT = b"00008-04_0", b"00008-03_0"
PACKS = {"6629995d-7d8a-4bbf-a7ee-289fa67e5c63": 10, "697e537f-b129-4e6e-9262-35ffe97e57cf": 21, "18c9dffa-2888-4f84-9c14-bec969fb8122": 55, "5de62d18-2a0b-4e84-98fe-e3cbd2c38952": 120,
         "3b889656-d0f4-4ba4-b4e1-3d4b3f81ac0b": 150, "da1f78ed-8d0f-4d6b-8b4f-ba00735ee109": 250, "bf581d72-eda0-48d9-bfcc-e7c04307a43e": 390, "07bc95b0-fd26-4ee6-877a-f7f6ed9a8b79": 600,
         "72d022fc-9eb4-49a9-b7a1-cff203c7d928": 675, "97cc63a6-8b81-40e5-9b00-cf26eb63ea02": 1400}          # the Xbox game's own numbers of its packs (HappyJewel.json there)
NONE, READY, ON = "", "ready", "on"
AGAIN = 30                        # seconds until something that did not work is tried again


class No(Exception):
    """why it cannot be done, for the player"""


def text_of(data):
    """the text of a save, None when it is not whole. Its own checksum says whether it is (zlib)"""
    try:
        z = zlib.decompressobj()
        text = z.decompress(base64.b64decode(data.rstrip(b"\0"), validate=True), MOST_TEXT)
    except (ValueError, zlib.error):
        return None
    return text if z.eof else None


def number(data, what):
    """the number that stands first in a save ("version") or in the index ("index"). The text is not read as JSON: real saves hold bytes that are no UTF-8"""
    text = text_of(data)
    found = text and re.search(what, text)
    return int(found[1]) if found else None


def newest(places):
    """which of the places 1 to 4 (0 is the index) counts; None = these are no whole save"""
    k = number(places[0], INDEX)
    return k + 1 if k is not None and 0 <= k < 4 and number(places[k + 1], DATA) is not None else None


def missions(places):
    """how many different missions this save has cleared, so that a player knows it again; None = it is no whole save"""
    k = newest(places)
    return None if k is None else len({int(n) >> 16 for n in re.findall(CLEARED, text_of(places[k]))})


def with_jewels(data, more):
    """the same save with so many more Happy Jewels that came in; fewer than none become jewels that were spent. None = it has no place for them"""
    text = text_of(data)
    if text is None or not re.search(NUMBERS, text):
        return None

    def change(key, by):
        nonlocal text
        found = re.search(rb'"%s"\s*:\s*\{\s*"element_"\s*:\s*(-?\d+)' % key, text)
        if found:
            text = text[:found.start(1)] + b"%d" % (int(found[1]) + by) + text[found.end(1):]
            return
        at = re.search(NUMBERS, text).end()                     # the game writes a number only once it has one
        last = text[at:].lstrip()[:1] == b"}"
        text = text[:at] + b'\n\t\t\t"%s":\n\t\t\t\n\t\t\t{\n\t\t\t\t"element_" : %d\n\t\t\t}%s' % (key, by, b"" if last else b",") + text[at:]
    found = re.search(rb'"%s"\s*:\s*\{\s*"element_"\s*:\s*(-?\d+)' % CAME, text)
    have = int(found[1]) if found else 0
    if max(have + more, 0) != have:
        change(CAME, max(have + more, 0) - have)
    if have + more < 0:
        change(SPENT, -(have + more))
    return base64.b64encode(zlib.compress(text, 6)) + b"\0"


def all_with_jewels(places, more):
    """(places, did it work)"""
    if not more:
        return list(places), True
    out = [places[0]] + [with_jewels(p, more) if p else b"" for p in places[1:]]
    return (list(places), False) if None in out else (out, True)


def mark(places):
    return hashlib.sha256(b"".join(b"%d:" % len(p) + p for p in places)).hexdigest()


class Sync:
    def __init__(self, accounts, store, purses, log):
        """accounts: hd_online.Accounts; store: saves.Saves; purses: jewels.Jewels"""
        self.accounts, self.store, self.purses, self.log = accounts, store, purses, log
        self.path, self.links = os.path.join(store.folder, "links.json"), {}
        if os.path.exists(self.path):                         # a file that cannot be read stops the server, as with the other files
            with open(self.path, encoding="ascii") as f:
                self.links = dict(json.load(f))
        self.locks, self.problems, self.again, self.tasks = {}, {}, set(), set()
        self.older()

    def older(self):
        """Links that an older version of this server has made: what the player chose then was not final, and a game that has not fetched it yet would overturn it.
        The save came from the PC and nobody has saved since, when it has the time of the PC's files."""
        for base, mine in list(self.links.items()):
            for guest, link in mine.items():
                if "waiting" in link or "keep" in link:
                    continue
                try:
                    have, when = self.store.read(base, int(guest)), self.raw(base, link["user"])[1]
                except OSError:
                    continue
                if have and have[0] == link["rev"] and have[1] == when and any(have[2]):
                    self.store.make_final(base, int(guest))
                    self.note(base, guest, dict(link, waiting=True))

    # ---- the files over there
    def folder(self):
        return os.path.dirname(os.path.abspath(self.accounts.path))

    def file(self, base, user, place):
        return os.path.join(self.folder(), str(int(base) + FOLDER[user]), *FILES[place].split("/"))

    def raw(self, base, user):
        out, when = [], 0.0
        for i in range(saves.PLACES):
            for n in range(20):
                try:
                    with open(self.file(base, user, i), "rb") as f:
                        out.append(f.read(saves.MOST + 1))
                        when = max(when, os.fstat(f.fileno()).st_mtime)
                    break
                except FileNotFoundError:
                    out.append(b"")
                    break
                except PermissionError:                       # Windows: the other server puts a new file there just now
                    if n == 19:
                        raise
                    time.sleep(0.05)
        return out, when

    def read(self, base, user):
        """(mark of the files, time of the last change, the five places checked; None when there is no save). Raises No"""
        try:
            got, when = self.raw(base, user)
            if (got, when) != self.raw(base, user):
                raise No("Your game on the PC is saving just now. Close it and try again.")
        except OSError as error:
            self.log("the WinDurango save of %s cannot be read: %s" % (base, type(error).__name__))
            raise No("Your PC save cannot be read just now. Close the game on the PC and try again in a minute.")
        is_, whole = mark(got), [p if len(p) <= saves.MOST else b"" for p in got]
        if not got[0]:
            return is_, when, None
        k = newest(whole)
        if k is None:
            raise No("Your PC save is not complete. Start the game on the PC once, let it save, close it and try again.")
        for i in range(1, saves.PLACES):
            version = number(whole[i], DATA)
            if i == k and version > VERSION:
                raise No("Your PC save is from a newer version of the game than 01.15.")
            if version is None or version > VERSION:          # one of the three older ones: the game can do without
                whole[i] = b""
        return is_, when, whole

    def packs(self, base, user):
        """Happy Jewels of packs that the PC game has not put into the save yet; only the account's own player has them there"""
        if user != 1:
            return 0
        try:
            with open(os.path.join(self.folder(), "jewel_balances.json"), encoding="utf-8") as f:
                mine = json.load(f).get(base, {})
            return sum(PACKS.get(k.lower(), 0) * n for k, n in mine.items() if type(n) is int and 0 < n < 10000)
        except FileNotFoundError:
            return 0
        except (OSError, ValueError, AttributeError) as error:
            self.log("jewel_balances.json cannot be read: %s" % type(error).__name__)
            raise No("The Happy Jewels of your PC version cannot be read just now. Try again in a minute.")

    def put(self, base, user, places):
        """writes as the WinDurango server does: a file beside it, then the name. The index comes last, so that it never leads to a place that is not there yet"""
        for i in (1, 2, 3, 4, 0):
            if not places[i]:
                continue
            path = self.file(base, user, i)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temp = "%s.%s.upload" % (path, secrets.token_hex(4))
            try:
                with open(temp, "wb") as f:
                    f.write(places[i])
                    f.flush()
                    os.fsync(f.fileno())
                for n in range(20):
                    try:
                        os.replace(temp, path)
                        break
                    except PermissionError:                   # Windows: somebody reads this file just now
                        if n == 19:
                            raise
                        time.sleep(0.05)
            finally:
                if os.path.exists(temp):
                    os.remove(temp)

    # ---- who is linked
    def keep(self, links):
        """False = it could not be written, and nothing has changed"""
        try:
            saves.write(self.path, links)
        except OSError as error:
            self.log("links.json could not be written: %s" % type(error).__name__)
            return False
        self.links = links
        return True

    def note(self, base, guest, link):
        mine = dict(self.links.get(base, {}))
        if link is None:
            mine.pop(str(guest), None)
        else:
            mine[str(guest)] = link
        return self.keep(dict(self.links, **{base: mine}))

    def known(self, base):
        self.accounts.get(base)                               # reads the player list again when it has changed
        return base in self.accounts.players                  # only a player of the WinDurango server has saves there

    def guests(self, base):
        """the further players on this account's consoles, in the order of the friends page"""
        return list(dict.fromkeys([g for g in self.purses.purses(base) if g != "0"] + [str(g) for g in self.store.guests(base) if g]))

    def state(self, base):
        """for the friends page"""
        if not self.known(base):
            return {"pcSave": NONE}
        there = [u for u in FOLDER if os.path.isfile(self.file(base, u, 0))]
        if base not in self.links:
            return {"pcSave": READY, "pcThere": there}
        mine = self.links[base]
        return {"pcSave": ON, "pcThere": there, "pcWaiting": bool(mine.get("0", {}).get("waiting")), "pcProblem": next((self.problems[k] for k in ((base, g) for g in mine) if k in self.problems), ""),
                "pcPlayers": [{"id": g, "user": mine.get(g, {}).get("user", 0), "save": self.store.has(base, int(g))} for g in self.guests(base)]}

    async def link(self, base, guest, user, keep):
        """keep: "pc", "here" or "": which save counts when both have one. Raises No, and then nothing has changed"""
        if not self.known(base):
            raise No("You have not played on this server's PC version yet.")
        async with self.lock(base):
            mine = self.links.get(base, {})
            if guest and (base not in self.links or str(guest) not in self.guests(base)) or (user == 1) != (guest == 0) or user not in FOLDER:
                raise No("There is no such player.")
            if any(link["user"] == user for link in mine.values()):
                raise No("This PC player is in step with somebody already.")
            there, here = (await asyncio.to_thread(self.read, base, user))[2], self.store.read(base, guest)
            if here is None:
                raise No("Your save here cannot be read. Ask the owner of this server.")
            if there and any(here[2]) and keep not in ("pc", "here"):
                raise No("There is a save on both sides. Load this page again.")
            before = mine.get(str(guest))
            if not self.note(base, guest, {"user": user, "keep": keep or "pc"}):
                raise No("That did not work. Try again in a minute.")
            try:
                await self.once(base, guest)
            except No:
                if before is None and len(self.links[base]) == 1:
                    self.keep({b: v for b, v in self.links.items() if b != base})
                else:
                    self.note(base, guest, before)
                raise

    async def unlink(self, base, guest):
        """both keep the save they have. Guest 0: everybody of this account"""
        async with self.lock(base):
            if base in self.links and not (self.note(base, guest, None) if guest else self.keep({b: v for b, v in self.links.items() if b != base})):
                raise No("That did not work. Try again in a minute.")
            for k in [k for k in self.problems if k[0] == base and (not guest or k[1] == str(guest))]:
                del self.problems[k]

    # ---- an earlier save
    def earlier(self, base):
        """for the friends page: what can be put back, and what counts now"""
        out = []
        for i, guest in enumerate([0] + [int(g) for g in self.guests(base)]):
            now, old = self.store.read(base, guest), self.store.backups(base, guest)
            about = lambda when, places: {"time": int(when), "missions": missions(places)}  # noqa: E731
            old = [dict(about(*x), id=name) for name, x in old.items() if not now or x[1] != now[2]]
            old = [x for x in old if x["missions"] is not None]
            if old:
                out.append({"id": str(guest), "number": i + 1, "now": about(*now[1:]) if now and any(now[2]) else None, "earlier": old})
        return out

    async def put_back(self, base, guest, name, playing):
        """This backup counts from now on, everywhere; the save it replaces becomes a backup. playing(): is the game running? Raises No, and then nothing has changed"""
        async with self.lock(base):
            found = self.store.backups(base, guest).get(name)
            if not found or newest(found[1]) is None:
                raise No("That save is not here any more. Load this page again.")
            if playing():                                     # a running game would write its own save over it
                raise No("Close Happy Dungeons on your PS4 or in shadPS4 first.")
            link = self.links.get(base, {}).get(str(guest))
            if not self.store.replace(base, guest, found[1], found[0], True):
                raise No("That did not work. Try again in a minute.")
            self.log("the player of %s_%s put back the save of %s" % (base, guest, name))
            if link:                                          # the PC gets it too, whatever is newer there: as if the player had chosen "here" for the first time
                self.note(base, guest, {"user": link["user"], "keep": "here"})
        if link:
            await self.sync(base, guest)

    def lock(self, base):
        return self.locks.setdefault(base, asyncio.Lock())

    # ---- keeping in step
    async def sync(self, base, guest):
        """True = both sides have the same now, or there is nothing to do. What went wrong is tried again (run), and the friends page says it"""
        if str(guest) not in self.links.get(base, {}):
            return True
        key = base, str(guest)
        try:
            async with self.lock(base):
                if str(guest) in self.links.get(base, {}):
                    await self.once(base, guest)
            self.problems.pop(key, None)
            self.again.discard(key)
            return True
        except No as why:
            self.problems[key] = str(why)
            self.again.add(key)
            return False

    def fetched(self, base, guest):
        """a device has loaded the save: now it is there, and the friends page may say so"""
        link = self.links.get(base, {}).get(str(guest), {})
        if link.get("waiting"):
            self.note(base, guest, dict(link, waiting=False))

    def soon(self, base, guest):
        """after a device has saved: it does not wait for the PC's files"""
        if str(guest) in self.links.get(base, {}):
            task = asyncio.get_running_loop().create_task(self.sync(base, guest))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def run(self):
        while True:
            await asyncio.sleep(AGAIN)
            for base, guest in list(self.again):
                if guest not in self.links.get(base, {}):
                    self.again.discard((base, guest))
                    continue
                link = self.links[base][guest]
                if link.get("writing") or (self.store.read(base, int(guest)) or [0])[0] != link.get("rev"):      # only what has to go to the PC; the other way waits for the title screen
                    await self.sync(base, int(guest))

    async def once(self, base, guest):
        for _ in range(3):                                    # a device may save while the files are being read
            link, here, purse = self.links[base][str(guest)], self.store.read(base, guest), self.purses.purses(base).get(str(guest), 0)
            if here is None:
                raise No("Your save here cannot be read. Ask the owner of this server.")
            rev, when, mine = here
            there = await asyncio.to_thread(self.read, base, link["user"])
            packs = await asyncio.to_thread(self.packs, base, link["user"])
            is_, pc_when, theirs = there
            writing, first = link.get("writing"), "keep" in link
            pc_new = bool(theirs) and not writing and (first or is_ != link["pc"])
            new = any(mine) and (first or writing or rev != link["rev"])
            if pc_new and new:
                new = link["keep"] == "here" if first else when >= pc_when
                pc_new, both = not new, True
            else:
                both = False
            if pc_new:
                counted = min(link.get("purse", 0), purse)
                places, done = await asyncio.to_thread(all_with_jewels, theirs, packs - counted)
                if (self.store.read(base, guest) or [None])[0] != rev:
                    continue
                if not self.store.replace(base, guest, places, pc_when, first):
                    raise No("Your PC save could not be stored here. It is tried again at the next title screen.")
                if not self.note(base, guest, {"user": link["user"], "pc": is_, "rev": rev + 1, "purse": counted if done else 0, "packs": packs if done else 0, "waiting": True}):
                    raise No("Your PC save could not be stored here. It is tried again at the next title screen.")
                self.log("the save %s_%s came from the PC version%s" % (base, guest, "; both had gone on, the one that was here is kept as a backup" if both else ""))
                return
            if new:
                counted = min(link.get("packs", 0), packs)
                places, done = await asyncio.to_thread(all_with_jewels, mine, purse - counted)
                if newest(places) is None:
                    raise No("Your save here is not complete, so it does not go to the PC. Start the game here once and let it save.")
                raw = (await asyncio.to_thread(self.raw, base, link["user"]))[0]
                if mark(raw) != is_:
                    continue
                link = {"user": link["user"], "pc": mark([n or o for n, o in zip(places, raw)]), "rev": rev, "purse": purse if done else 0, "packs": counted if done else 0, "waiting": False}
                try:
                    if both and theirs:
                        self.store.back_up(base, guest, 1, pc_when, theirs)
                    if not self.note(base, guest, dict(link, writing=True)):
                        raise OSError("links.json")
                    await asyncio.to_thread(self.put, base, link["user"], places)
                except OSError as error:
                    self.log("the save %s_%s could not go to the PC version: %s" % (base, guest, type(error).__name__))
                    raise No("Your save could not go to the PC version yet. The server tries again every half minute.")
                self.note(base, guest, link)
                self.log("the save %s_%s went to the PC version%s" % (base, guest, "; both had gone on, the PC's is kept as a backup" if both and theirs else ""))
                return
            if not first and rev != link["rev"]:              # deleted here: the PC keeps its save, and it does not come back by itself
                self.note(base, guest, dict(link, rev=rev))
            return
        raise No("Your save is being changed just now. Try again in a minute.")
