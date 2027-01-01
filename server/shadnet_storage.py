"""What the games of shadPS4 players keep on a server: score boards (commands 30 to 38), a title's numbers and files for each player (201 to 213),
the title's own files (214) and trophies (301, 302). For every game, not only Happy Dungeons: shadPS4 knows one server at a time.

All in one SQLite file of this server ("shadnetData" in the config). Back it up. What one player may keep is limited (PLAYER_BYTES, PLAYER_ROWS).
A title's own files lie in the folder "titleFiles" as <communication id>-<slot>.tss; the server's owner puts them there, nobody else can."""
import json
import os
import sqlite3
import struct
import time

from shadnet_messages import Broken, blob, read, unblob, write
from shadnet_rooms import No

MALFORMED, INVALID, INVALID_INPUT, UNAUTHORIZED, NOT_SAVED, NOT_FOUND = 1, 2, 3, 23, 24, 26
NOT_BEST, WRONG_SCORE, HAS_DATA, NOT_SO, TOO_LARGE = 29, 30, 31, 32, 34
BOARD = {"ranks": 100, "force": 0, "ascending": 0, "data_ranks": 10, "data_size": 6000000}        # a board nobody has described in the config ("scoreBoards")
YEAR_1 = 62135596800                              # seconds from the year 1 to 1970: dates here are microseconds since then
PLAYER_BYTES, PLAYER_ROWS = 64 << 20, 20000       # all of one player's files, and how many entries of each kind
MOST_DATA, MOST_TEXT, MOST_INFO = 1 << 20, 1024, 4096
MOST_SLOTS, MOST_USERS, MOST_SCORES = 64, 101, 100
MOST_TROPHIES, MOST_TROPHY = 1024, 4095
FILE_SLOTS, FILE_SIZE, FIRST_FILE_SIZE = 16, 4 << 20, 64 << 10
TABLES = """
CREATE TABLE IF NOT EXISTS scores (title TEXT, board INTEGER, player TEXT, character INTEGER, score INTEGER, date INTEGER, comment TEXT, info BLOB, data BLOB,
    PRIMARY KEY (title, board, player, character));
CREATE INDEX IF NOT EXISTS scores_by_player ON scores (player);
CREATE TABLE IF NOT EXISTS numbers (title TEXT, owner TEXT, slot INTEGER, value INTEGER, date INTEGER, author TEXT, PRIMARY KEY (title, owner, slot));
CREATE INDEX IF NOT EXISTS numbers_by_author ON numbers (author);
CREATE TABLE IF NOT EXISTS files (title TEXT, owner TEXT, slot INTEGER, data BLOB, info BLOB, date INTEGER, author TEXT, PRIMARY KEY (title, owner, slot));
CREATE INDEX IF NOT EXISTS files_by_author ON files (author);
CREATE TABLE IF NOT EXISTS trophies (player TEXT, title TEXT, trophy INTEGER, time INTEGER, PRIMARY KEY (player, title, trophy));
"""


def today():
    return time.time_ns() // 1000 + YEAR_1 * 1000000


def unix(t):
    """when a trophy was earned, in seconds since 1970, whatever unit the emulator counted in"""
    for most, by, off in ((10 ** 11, 1, 0), (10 ** 14, 10 ** 3, 0), (10 ** 16, 10 ** 6, 0), (10 ** 17, 10 ** 6, YEAR_1)):
        if t < most:
            return max(t // by - off, 0)
    return t // 10 ** 9


class Storage:
    def __init__(self, net, config, log):
        self.net, self.log, self.folder = net, log, config["titleFiles"]
        self.boards = {name: dict(BOARD, **b) for name, b in config["scoreBoards"].items()}
        if any(set(b) != set(BOARD) or not all(isinstance(v, int) and v >= 0 for v in b.values()) for b in self.boards.values()):
            raise ValueError("scoreBoards: " + json.dumps(BOARD))      # a mistake stops the server at its start
        self.db = sqlite3.connect(config["shadnetData"], isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(TABLES)
        self.commands = {31: (self.record, "RecordScore"), 33: (self.score_data, "ScoreData"), 34: (self.score_range, "ScoreRange"), 35: (self.scores_of_friends, "ScoresOfFriends"),
                         36: (self.scores_by_name, "ScoresByName"), 37: (self.scores_by_number, "ScoresByNumber"), 38: (self.score_data, "ScoreDataOf"),
                         201: (self.set_data, "SetData"), 202: (self.get_data, "GetData"), 203: (self.set_numbers, "SetVariables"), 204: (self.get_numbers, "GetVariables"),
                         205: (self.add_number, "AddVariable"), 206: (self.get_statuses, "GetVariables"), 207: (self.statuses_of_users, "DataOfUsers"),
                         208: (self.statuses_of_friends, "OfFriends"), 209: (self.drop_data, "GetVariables"), 210: (self.numbers_of_users, "VariablesOfUsers"),
                         211: (self.try_number, "TryVariable"), 212: (self.numbers_of_friends, "OfFriends"), 213: (self.drop_numbers, "DropVariables"),
                         214: (self.title_file, "AskFile"), 301: (self.unlock, "Trophy"), 302: (self.sync_trophies, "Trophies")}

    def close(self):
        self.db.close()

    def answer(self, p, command, body):
        if len(body) < 12:
            raise Broken("no title")
        title = body[:12].rstrip(b"\0").decode("ascii", "replace")
        if any(not (c.isalnum() or c in "_-") for c in title):
            raise No(INVALID_INPUT)
        if not title and command not in (301, 302):
            title = p.title                       # a game without a communication id: still not mixed with the others
        if not title:
            raise No(INVALID_INPUT)
        try:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if command == 30:
                    if len(body) != 16:
                        raise Broken("board")
                    out = blob(write("Board", **self.board(title, struct.unpack_from("<I", body, 12)[0])))
                elif command == 32:
                    asked, rest = unblob(body[12:], more=True)
                    out = self.record_data(p, title, read("RecordData", asked), unblob(rest))
                else:
                    do, shape = self.commands[command]
                    out = do(p, title, read(shape, unblob(body[12:])))
                self.db.execute("COMMIT")
                return out
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        except sqlite3.Error as error:
            self.log("shadPS4's games: not saved, %s" % error)
            raise No(NOT_SAVED)

    def forget(self, base):
        """the player's login is deleted"""
        for table, who in (("scores", "player"), ("numbers", "owner"), ("files", "owner"), ("trophies", "player")):
            self.db.execute("DELETE FROM %s WHERE %s = ?" % (table, who), (base,))

    def room_for(self, p, table, who, size=0):
        """stops a player who would fill the disk"""
        if self.db.execute("SELECT COUNT(*) FROM %s WHERE %s = ?" % (table, who), (p.base,)).fetchone()[0] >= PLAYER_ROWS:
            raise No(NOT_SAVED)
        if size and size + sum(self.db.execute("SELECT COALESCE(SUM(LENGTH(data)), 0) FROM %s WHERE %s = ?" % (t, w), (p.base,)).fetchone()[0]
                               for t, w in (("scores", "player"), ("files", "author"))) > PLAYER_BYTES:
            raise No(TOO_LARGE)

    # ---- score boards
    def board(self, title, number):
        return self.boards.get("%s/%d" % (title, number), BOARD)

    def order(self, b):
        """what comes first on a board"""
        return "score %s, date, player, character" % ("ASC" if b["ascending"] else "DESC")

    def ranked(self, title, number, where="", args=(), limit=""):
        """(player, character, rank, score, date, has data, comment, info, shared rank): only who is on the board"""
        b = self.board(title, number)
        up = "ASC" if b["ascending"] else "DESC"
        return self.db.execute("SELECT * FROM (SELECT player, character, ROW_NUMBER() OVER (ORDER BY %s) AS place, score, date, data IS NOT NULL, comment, info, "
                               "RANK() OVER (ORDER BY score %s) FROM scores WHERE title = ? AND board = ?) WHERE place <= ? %s ORDER BY place %s"
                               % (self.order(b), up, where, limit), (title, number, b["ranks"], *args)).fetchall()

    def scores(self, title, r, rows, hits=0):
        total, last = self.db.execute("SELECT COUNT(*), MAX(date) FROM scores WHERE title = ? AND board = ?", (title, r.board)).fetchone()
        ranks = [write("Rank", name=self.net.store.name(x[0]), character=x[1], rank=x[2], score=x[3], date=x[4], data=x[5], number=int(x[0]), shared=x[8]) if x else b"" for x in rows]
        return blob(write("Scores", ranks=ranks, comments=[x[6] if x else "" for x in rows] if r.comments else [], hits=hits,
                          infos=[write("Info", info=x[7]) if x else b"" for x in rows] if r.infos else [], sorted=last or today(), total=min(total, self.board(title, r.board)["ranks"])))

    def record(self, p, title, r):
        b, date = self.board(title, r.board), today()
        if len(r.comment) > MOST_TEXT or len(r.info) > MOST_INFO:
            raise No(TOO_LARGE)
        was = self.db.execute("SELECT score, date FROM scores WHERE title = ? AND board = ? AND player = ? AND character = ?", (title, r.board, p.base, r.character)).fetchone()
        if was:
            if r.seen and was[1] > r.seen:
                raise No(NOT_SO)
            if not b["force"] and (r.score > was[0] if b["ascending"] else r.score < was[0]):
                raise No(NOT_BEST)
        else:
            self.room_for(p, "scores", "player")
        self.db.execute("INSERT OR REPLACE INTO scores VALUES (?,?,?,?,?,?,?,?,NULL)", (title, r.board, p.base, r.character, r.score, date, r.comment, r.info))
        mine = self.ranked(title, r.board, "AND player = ? AND character = ?", (p.base, r.character))
        return struct.pack("<I", mine[0][2] if mine else b["ranks"] + 1)

    def record_data(self, p, title, r, data):
        if len(data) > self.board(title, r.board)["data_size"]:
            raise No(TOO_LARGE)
        mine = self.ranked(title, r.board, "AND player = ? AND character = ?", (p.base, r.character))
        if not mine:
            raise No(NOT_FOUND)
        if mine[0][3] != r.score:
            raise No(WRONG_SCORE)
        if mine[0][5]:
            raise No(HAS_DATA)
        self.room_for(p, "scores", "player", len(data))
        self.db.execute("UPDATE scores SET data = ? WHERE title = ? AND board = ? AND player = ? AND character = ?", (data, title, r.board, p.base, r.character))
        return b""

    def score_data(self, p, title, r):
        who = r.name if hasattr(r, "name") else r.number
        if not who:
            raise Broken("nobody")
        row = self.db.execute("SELECT data FROM scores WHERE title = ? AND board = ? AND player = ? AND character = ?", (title, r.board, self.net.known(who), r.character)).fetchone()
        if not row or row[0] is None:
            raise No(NOT_FOUND)
        return blob(row[0])

    def score_range(self, p, title, r):
        first = max(r.first, 1)
        return self.scores(title, r, self.ranked(title, r.board, "AND place >= ? AND place < ?", (first, first + min(r.count, MOST_SCORES))))

    def scores_of_friends(self, p, title, r):
        who = ([p.base] if r.me else []) + self.net.store.friends_of(p.base)
        rows = self.ranked(title, r.board, "AND character = 0 AND player IN (%s)" % ",".join("?" * len(who)), who)
        return self.scores(title, r, rows[max(r.first, 1) - 1:][:r.count or MOST_SCORES], len(rows))

    def scores_by(self, title, r, who):
        rows = [self.ranked(title, r.board, "AND player = ? AND character = ?", (base, character)) if base else None for base, character in who[:MOST_USERS]]
        return self.scores(title, r, [x[0] if x else None for x in rows])

    def scores_by_name(self, p, title, r):
        return self.scores_by(title, r, [(self.net.known(w.name), w.character) for w in r.who])

    def scores_by_number(self, p, title, r):
        return self.scores_by(title, r, [(self.net.known(w.number), w.character) for w in r.who])

    # ---- trophies
    def earned(self, p, title, all_):
        for t in all_:
            if not 0 <= t.trophy <= MOST_TROPHY:
                raise No(INVALID_INPUT)
        if all_:
            self.room_for(p, "trophies", "player")
        now = int(time.time())
        for t in all_:                            # the first time counts
            self.db.execute("INSERT INTO trophies VALUES (?,?,?,?) ON CONFLICT (player, title, trophy) DO UPDATE SET time = MIN(time, excluded.time)", (p.base, title, t.trophy, min(unix(t.time) or now, now)))

    def unlock(self, p, title, r):
        self.earned(p, title, [r])
        return b""

    def sync_trophies(self, p, title, r):
        if len(r.all) > MOST_TROPHIES:
            raise No(INVALID_INPUT)
        self.earned(p, title, r.all)
        rows = self.db.execute("SELECT trophy, time FROM trophies WHERE player = ? AND title = ? ORDER BY trophy", (p.base, title))
        return blob(write("Trophies", all=[write("Trophy", trophy=a, time=b) for a, b in rows]))

    # ---- a title's numbers and files for each player
    def owner(self, p, r, writing=False):
        """whose: a player's number, or ":" and the name of a made-up player of the title, whom every player of it may write"""
        if r.virtual:
            if len(r.virtual) > 64:
                raise No(INVALID_INPUT)
            return ":" + r.virtual
        base = self.net.known(r.owner_number) if r.owner_number else self.net.known(r.owner) if r.owner else p.base
        if writing and base != p.base:
            raise No(UNAUTHORIZED)
        if not base:
            raise No(NOT_FOUND)
        return base

    def slots(self, slots):
        if not 1 <= len(slots) <= MOST_SLOTS or min(slots) < 0 or max(slots) > 0xFFFF:
            raise No(INVALID_INPUT)
        return slots

    def people(self, *kinds):
        """the players of a list, in its order: real ones by number or name, or made-up ones. None = nobody"""
        numbers, names, virtuals = kinds
        if max(map(len, kinds)) > MOST_USERS:
            raise No(INVALID_INPUT)
        return [":" + v for v in virtuals] if virtuals else [self.net.known(x) for x in numbers or names]

    def naming(self, owner):
        """the fields that say whose it is"""
        if not owner or owner[0] == ":":
            return {"owner": owner[1:] if owner else ""}
        return {"owner": self.net.store.name(owner), "owner_number": int(owner)}

    def row(self, table, title, owner, slot):
        what = "value, date, author" if table == "numbers" else "LENGTH(data), date, author, info"
        return owner and self.db.execute("SELECT %s FROM %s WHERE title = ? AND owner = ? AND slot = ?" % (what, table), (title, owner, slot)).fetchone()

    def variable(self, owner, row, old=None):
        if not row:
            return write("Variable", **self.naming(owner))
        return write("Variable", there=True, value=row[0], old=row[0] if old is None else old, date=row[1], author=self.net.store.name(row[2]), author_number=int(row[2]), **self.naming(owner))

    def status(self, owner, row):
        if not row:
            return write("Status_", **self.naming(owner))
        return write("Status_", there=True, date=row[1], author=self.net.store.name(row[2]), size=row[0], info=row[3], author_number=int(row[2]), **self.naming(owner))

    def guard(self, r, row):
        """only if the last change is that player's, and not newer than that date"""
        if r.by_author and (not row or row[2] != self.net.known(r.author_number or r.author)) or r.by_date and (not row or row[1] > r.date):
            raise No(NOT_SO)

    def put(self, p, title, owner, slot, number, row):
        number = (number + (1 << 63)) % (1 << 64) - (1 << 63)
        if not row:
            self.room_for(p, "numbers", "author")
        self.db.execute("INSERT OR REPLACE INTO numbers VALUES (?,?,?,?,?,?)", (title, owner, slot, number, today(), p.base))

    def set_numbers(self, p, title, r):
        owner = self.owner(p, r, True)
        if len(r.values) != len(self.slots(r.slots)):
            raise No(INVALID_INPUT)
        for slot, v in zip(r.slots, r.values):
            self.put(p, title, owner, slot, v, self.row("numbers", title, owner, slot))
        return b""

    def get_numbers(self, p, title, r):
        owner = self.owner(p, r)
        return blob(write("Variables", all=[self.variable(owner, self.row("numbers", title, owner, s)) for s in self.slots(r.slots)]))

    def add_number(self, p, title, r):
        owner, (slot,) = self.owner(p, r, True), self.slots([r.slot])
        row = self.row("numbers", title, owner, slot)
        self.guard(r, row)
        old = row[0] if row else 0
        self.put(p, title, owner, slot, old + r.value, row)
        return blob(write("Variables", all=[self.variable(owner, self.row("numbers", title, owner, slot), old)]))

    def try_number(self, p, title, r):
        """writes only if the given number compares so with the one that is there: equal, not equal, greater, not less, less, not greater"""
        owner, (slot,) = self.owner(p, r, True), self.slots([r.slot])
        row = self.row("numbers", title, owner, slot)
        self.guard(r, row)
        with_ = r.compare if r.compares else r.value
        if not 1 <= r.how <= 6:
            raise No(INVALID_INPUT)
        if row and not [with_ == row[0], with_ != row[0], with_ > row[0], with_ >= row[0], with_ < row[0], with_ <= row[0]][r.how - 1]:
            return blob(write("Variables", all=[self.variable(owner, row)]))
        self.put(p, title, owner, slot, r.value, row)
        return blob(write("Variables", all=[self.variable(owner, self.row("numbers", title, owner, slot), row[0] if row else 0)]))

    def drop_numbers(self, p, title, r, table="numbers"):
        owner = self.owner(p, r, True)
        self.db.executemany("DELETE FROM %s WHERE title = ? AND owner = ? AND slot = ?" % table, [(title, owner, s) for s in self.slots(r.slots)])
        return b""

    def drop_data(self, p, title, r):
        return self.drop_numbers(p, title, r, "files")

    def numbers_of_users(self, p, title, r):
        who = self.people(r.numbers, r.names, r.virtuals)
        return blob(write("Variables", all=[self.variable(o, self.row("numbers", title, o, r.slot)) for o in who]))

    def statuses_of_users(self, p, title, r):
        who = self.people(r.numbers, r.names, r.virtuals)
        return blob(write("Statuses", all=[self.status(o, self.row("files", title, o, r.slot)) for o in who]))

    def of_friends(self, p, title, r, table):
        """the friends who have something there, in the order that is asked for; how many in all"""
        who = ([p.base] if r.me else []) + self.net.store.friends_of(p.base)
        rows = [(o, row) for o in who if (row := self.row(table, title, o, r.slot))]
        by, down = {2: (1, False), 3: (0, True), 4: (0, False)}.get(r.order, (1, True))
        rows.sort(key=lambda x: x[1][by], reverse=down)
        return rows[r.first:][:min(r.count or 100, 100)], len(rows)

    def numbers_of_friends(self, p, title, r):
        rows, total = self.of_friends(p, title, r, "numbers")
        return blob(write("Variables", all=[self.variable(o, row) for o, row in rows], total=total))

    def statuses_of_friends(self, p, title, r):
        rows, total = self.of_friends(p, title, r, "files")
        return blob(write("Statuses", all=[self.status(o, row) for o, row in rows], total=total))

    def set_data(self, p, title, r):
        owner, (slot,) = self.owner(p, r, True), self.slots([r.slot])
        if len(r.data) > MOST_DATA or len(r.info) > MOST_INFO:
            raise No(TOO_LARGE)
        row = self.row("files", title, owner, slot)
        self.guard(r, row)
        self.db.execute("DELETE FROM files WHERE title = ? AND owner = ? AND slot = ?", (title, owner, slot))
        self.room_for(p, "files", "author", len(r.data))
        self.db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?)", (title, owner, slot, r.data, r.info, today(), p.base))
        return b""

    def get_data(self, p, title, r):
        owner = self.owner(p, r)
        row = self.row("files", title, owner, r.slot)
        data = self.db.execute("SELECT data FROM files WHERE title = ? AND owner = ? AND slot = ?", (title, owner, r.slot)).fetchone() if row else (b"",)
        return blob(write("Data", status=self.status(owner, row), data=data[0]))

    def get_statuses(self, p, title, r):
        owner = self.owner(p, r)
        return blob(write("Statuses", all=[self.status(owner, self.row("files", title, owner, s)) for s in self.slots(r.slots)]))

    # ---- a title's own files
    def title_file(self, p, title, r):
        if not 0 <= r.slot < FILE_SLOTS:
            raise No(INVALID)
        path = os.path.join(self.folder, "%s-%d.tss" % (title, r.slot))
        try:
            st = os.stat(path)
            if st.st_size > (FILE_SIZE if r.slot else FIRST_FILE_SIZE):
                raise No(TOO_LARGE)
            with open(path, "rb") as f:
                data, date = f.read(FILE_SIZE), int(st.st_mtime)
        except OSError:
            return blob(write("File"))
        if r.if_there and r.how == 0 and date <= r.date:
            return blob(write("File", how=2, date=date))
        part = (r.from_there or r.to_there) and not (r.if_there and r.how == 1 and date > r.date)       # a part of a file that has changed is worth nothing: all of it
        if not part:
            return blob(write("File", date=date, size=len(data), data=data))
        last = min(r.last, len(data) - 1) if r.to_there else len(data) - 1
        if r.first > last:
            raise No(INVALID)
        return blob(write("File", how=1, date=date, size=last - r.first + 1, data=data[r.first:last + 1]))
