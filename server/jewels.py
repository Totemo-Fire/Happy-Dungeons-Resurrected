"""Happy Jewels of the players: how many each account has, in one JSON file of this server.

{xuidBase: {guest: {"jewels": n, "spend": [number, amount], "undone": number}}}. Guest "0" is the account's own player;
others are further players on the same console (their console user number). The file is written before anybody is told
that something changed, so a balance the game has seen survives a crash of the server."""
import json
import os

PACKS = (10, 21, 55, 120, 150, 250, 390, 600, 675, 1400)     # the game's own packs (HappyJewel.json)
MOST = 999999
GUESTS = 3                                                    # a console has four players at most
OK, TOO_FEW, NOT_NOW = 0, 1, 2


class Jewels:
    def __init__(self, path, log):
        self.path, self.log, self.all = path, log, {}
        if os.path.exists(path):                              # a file that cannot be read stops the server: starting
            with open(path, encoding="utf-8") as f:           # with nothing would wipe everybody's balance
                self.all = json.load(f)
            for purses in self.all.values():
                for p in purses.values():
                    if type(p["jewels"]) is not int or not 0 <= p["jewels"] <= MOST:
                        raise ValueError("%s: broken balance" % path)

    def purses(self, base):
        """the balances of an account: {guest: jewels}, its own player always first"""
        mine = self.all.get(base, {})
        return dict({"0": 0}, **{g: p["jewels"] for g, p in mine.items()})

    def change(self, base, guest, new):
        """stores one player's record; False = it could not be written, and nothing has changed"""
        old = self.all.get(base)
        self.all[base] = dict(old or {}, **{guest: new})
        temp = self.path + ".tmp"
        try:
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(self.all, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
            return True
        except OSError as error:
            self.log("Happy Jewels not saved: %s" % type(error).__name__)
            if old is None:
                del self.all[base]
            else:
                self.all[base] = old
            return False

    def ask(self, base, guest, amount, number):
        """(status, balance) for the game. amount 0: only the balance; with a number, first take that spend back (the
        game never got its answer). Each spend has its own number."""
        guest = str(guest)
        mine = self.all.get(base, {})
        p = mine.get(guest)
        if p is None:
            if guest != "0" and sum(g != "0" for g in mine) >= GUESTS:
                return NOT_NOW, 0
            p = {"jewels": 0}
            if guest != "0" and not self.change(base, guest, p):     # so that the web page can show this player
                return NOT_NOW, 0
        new = dict(p)
        if amount:
            if new.get("undone") == number or amount > p["jewels"]:
                return TOO_FEW, p["jewels"]
            new["jewels"] -= amount
            new["spend"] = [number, amount]
        elif number and new.get("undone") != number:
            if new.get("spend", [0])[0] == number:
                new["jewels"] = min(MOST, new["jewels"] + new.pop("spend")[1])
            new["undone"] = number                            # and never again, should it still arrive
        if new != p and not self.change(base, guest, new):
            return NOT_NOW, p["jewels"]
        return OK, new["jewels"]

    def add(self, base, guest, pack):
        """a pack from the web page; an error text or None"""
        p = self.all.get(base, {}).get(guest) or ({"jewels": 0} if guest == "0" else None)
        if p is None or pack not in PACKS:
            return "There is no such player or pack."
        if p["jewels"] + pack > MOST:
            return "That is more Happy Jewels than a player can have."
        return None if self.change(base, guest, dict(p, jewels=p["jewels"] + pack)) else "That did not work. Try again in a minute."
