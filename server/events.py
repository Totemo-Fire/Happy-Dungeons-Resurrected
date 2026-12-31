"""The event files that games fetch at the title screen (events, shops, Happy Cards and their pictures).

They lie in one folder. Files directly in it go to everybody, always. calendar.json in it names folders whose files are added, or replace those of the same name, for a time:

  [{"folder": "halloween", "from": "10-20", "to": "11-02"},
   {"folder": "launch party", "from": "2027-01-15 18:00", "to": "2027-01-17 23:59"}]

Dates count in UTC; without a year they come back every year; "to" without a time is that whole day. If two are on, the later line counts. Changes are seen without a restart: a game has
the new files at its next visit to the title screen. A calendar with a mistake changes nothing: the last good one stays.
The files themselves belong to the game's publisher and do not come with this server."""
import datetime
import hashlib
import json
import os
import re

# the 44 names of the game, in its own order; None = never delivered
NAMES = [None, None, "permission.pak", "presentation.pak", "shop_catalog.bin", "happy_card.pak", "EventExtra.pak", "EventCampaign.pak", "event_gacha.pak", "event_order.pak", "event_bonus.pak",
         "Dictionary.pak", "Pic_Top01.jpg", "Pic_Top02.jpg"] + ["Pic_Loading%02d.jpg" % i for i in range(1, 5)] + ["Pic_eventEX.jpg", "Pic_eventCP.jpg"] + [
         "Pic_GameHome%02d.jpg" % i for i in range(1, 9)] + ["Pic_CardMain%02d.jpg" % i for i in range(1, 8)] + ["Pic_CardPack%02d.png" % i for i in range(1, 8)] + ["Pic_imageEX01.jpg", "Pic_ruleCP.jpg"]
MOST = 32 << 20                   # bytes in one file
DAY = re.compile(r"(?:(\d{4})-)?(\d{2})-(\d{2})(?: (\d{2}):(\d{2}))?")


def moment(text, end):
    """(year or None, (month, day, hour, minute))"""
    m = DAY.fullmatch(text) if isinstance(text, str) else None
    if not m:
        raise ValueError("%r is no date like 10-31, 2026-10-31 or 2026-10-31 18:00" % (text,))
    year, month, day = int(m[1]) if m[1] else None, int(m[2]), int(m[3])
    hour, minute = (int(m[4]), int(m[5])) if m[4] else (23, 59) if end else (0, 0)
    datetime.datetime(year or 2024, month, day, hour, minute)
    return year, (month, day, hour, minute)


class Event:
    def __init__(self, row):
        if not isinstance(row, dict) or set(row) != {"folder", "from", "to"}:
            raise ValueError("each line needs folder, from and to, and nothing else")
        self.folder = row["folder"]
        if not isinstance(self.folder, str) or not self.folder.strip(". ") or re.search(r'[/\\:]', self.folder):
            raise ValueError("%r is no name of a folder" % (self.folder,))
        self.start, self.end = moment(row["from"], False), moment(row["to"], True)
        if (self.start[0] is None) != (self.end[0] is None):
            raise ValueError("%s: a year in both dates or in none" % self.folder)
        if self.start[0] and self.start > self.end:
            raise ValueError("%s ends before it begins" % self.folder)

    def on(self, now):
        at = (now.month, now.day, now.hour, now.minute)
        if self.start[0]:
            return self.start <= (now.year, at) <= self.end
        a, b = self.start[1], self.end[1]
        return a <= at <= b if a <= b else at >= a or at <= b          # over New Year


class Events:
    def __init__(self, folder, log, now=lambda: datetime.datetime.now(datetime.timezone.utc)):
        self.folder, self.log, self.now = folder, log, now
        self.calendar, self.stamp, self.known, self.said, self.were = [], None, {}, set(), None
        os.makedirs(folder, exist_ok=True)      # so that it is seen where the files belong

    def say(self, text):
        if text not in self.said:               # each remark once
            self.said.add(text)
            self.log(text)

    def read_calendar(self):
        path = os.path.join(self.folder, "calendar.json")
        try:
            s = os.stat(path)
        except OSError:
            self.calendar, self.stamp = [], None
            return
        if self.stamp == (s.st_mtime_ns, s.st_size):
            return
        self.stamp = (s.st_mtime_ns, s.st_size)
        try:
            with open(path, encoding="utf-8-sig") as f:
                rows = json.load(f)
            if not isinstance(rows, list):
                raise ValueError("it has to be a list")
            self.calendar = [Event(r) for r in rows]
        except (OSError, ValueError) as error:
            self.log("event calendar not used, the last good one stays: %s" % error)

    def look(self, path, name):
        """(size, 8 bytes of its hash) of a file, None = not to be sent"""
        try:
            s = os.stat(path)
            key = (s.st_mtime_ns, s.st_size)
            if self.known.get(path, (None,))[0] != key:
                about = None
                if not 0 < s.st_size <= MOST:
                    self.say("event file %s is not sent: it has %d bytes" % (path, s.st_size))
                else:
                    with open(path, "rb") as f:
                        data = f.read()
                    about = (len(data), hashlib.sha256(data).digest()[:8])
                    if name == "EventCampaign.pak" and not (data[:3] == b"KPK" and 1500000 <= int.from_bytes(data[8:12], "little") < 1600000):
                        self.say("event file %s is not for game version 01.15: the game will not show its quests" % path)
                self.known[path] = (key, about)
            return self.known[path][1]
        except OSError:
            return None

    def files(self):
        """{place 0 to 43: (path, size, hash)}: what is on now"""
        self.read_calendar()
        on = [e for e in self.calendar if e.on(self.now())]
        if [e.folder for e in on] != self.were:
            self.were = [e.folder for e in on]
            self.log("events on now: %s" % (", ".join(self.were) or "none from the calendar"))
        out = {}
        for folder in [self.folder] + [os.path.join(self.folder, e.folder) for e in on]:
            if folder != self.folder and not os.path.isdir(folder):
                self.say("the calendar names a folder that is not there: %s" % folder)
            for i, name in enumerate(NAMES):
                about = name and self.look(os.path.join(folder, name), name)
                if about:
                    out[i] = (os.path.join(folder, name),) + about
        return out

    def content(self, place, mark):
        """the bytes of a file the game was told about, b"" = it is another one by now"""
        path, size, own = self.files().get(place, ("", 0, b""))
        if not path or own != mark:
            return b""
        try:
            with open(path, "rb") as f:
                data = f.read(MOST + 1)
        except OSError:
            return b""
        return data if hashlib.sha256(data).digest()[:8] == mark else b""
