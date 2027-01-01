"""shadPS4's own matchmaking, for the other games of our players: rooms, who is in them, their data and messages (commands 100 to 116), and the
little UDP question by which an emulator learns where it is reached from outside (port: shadnetPort + 1, where shadPS4 looks for it).

Happy Dungeons does not use it: its lobbies are hd_online.py's, which real PS4s can join too. Rooms live in memory only and end with their last
player; each title sees its own. One player is in one room at a time."""
import asyncio
import socket
import struct
import time

from shadnet_messages import blob, read, unblob, write

ROOM_MISSING, ALREADY_IN_ROOM, ROOM_FULL = 14, 15, 16
INVALID_INPUT, TOO_SOON, UNAUTHORIZED, NOT_FOUND, BLOCKED, TOO_LARGE = 3, 4, 23, 26, 27, 34
N_ROOM, N_MESSAGE = 10, 11
JOINED, LEFT, KICKED, ROOM_DATA, MEMBER_DATA = 0x1101, 0x1102, 0x1103, 0x1106, 0x1107
BY_LEAVING, BY_KICK, BY_SERVER = 1, 2, 4
KICKED_ERROR = 0xFF000019 - (1 << 32)
SAID = 0x2102
ALL, ONE, SEVERAL = 1, 2, 3
FULL, NAT, HIDDEN = 0x20000000, 0x04000000, 0x10000000        # room flags
OWNER = 0x80000000                                             # a member's flag
NUMBERS = range(0x4C, 0x54)                                    # attributes: numbers and data to search by, data for everybody, for the room, of a member
SEARCH, OUTSIDE, INSIDE, MINE = (0x54,), (0x55, 0x56), (0x57, 0x58), 0x59
PS4 = 3
MOST_SLOTS, MOST_FOUND, MOST_DATA, MOST_USER_DATA = 64, 20, 1024, 4096
TESTS = {1: int.__eq__, 2: int.__ne__, 3: int.__lt__, 4: int.__le__, 5: int.__gt__, 6: int.__ge__}
WHERE = b"\xff\x83\xff\xff\xff\xff"                            # head of the UDP question and of its answer


class No(Exception):
    """This cannot be done: shadPS4 gets this error number."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def now():
    return time.time_ns() // 1000


def attr(a):
    if len(a.data) > MOST_DATA:
        raise No(TOO_LARGE)
    return a.data


class Member:
    def __init__(self, p, number, team, attrs, blocked=()):
        self.p, self.id, self.team, self.flags, self.joined = p, number, team, 0, now()
        self.data, self.date, self.blocked, self.group = None, self.joined, set(blocked), 0
        for a in attrs[:1]:
            self.data = a.id, attr(a)

    def shape(self, room):
        address, port = room.net.place_of(self.p)
        mine = self.data and [write("Attr", id=self.data[0], data=self.data[1], date=self.date)]
        return write("Member", name=self.p.name, id=self.id, team=self.team, owner=room.owner == self.id, attrs=mine or [], joined=self.joined,
                     flags=self.flags | (OWNER if room.owner == self.id else 0), address=address, port=port, group_id=self.group, number=int(self.p.base), platform=PS4)


class Room:
    def __init__(self, net, number, p, r):
        self.net, self.id, self.title = net, number, p.title
        self.slots = min(max(r.slots, 1), MOST_SLOTS)
        self.world, self.lobby, self.flags = r.world or (0 if r.lobby else 1), r.lobby, r.flags & ~FULL
        self.password_slots = r.password_slots if r.masked else 0
        self.allowed = {*map(str, r.allowed_numbers), *(n.lower() for n in r.allowed_names)}
        self.blocked = {*map(str, r.blocked_numbers), *(n.lower() for n in r.blocked_names)}
        self.numbers = {a.id: a.value for a in r.numbers if a.id in NUMBERS}
        self.data, self.members, self.turn = {}, {}, {}
        self.groups = [(g.slots, g.closed, g.labelled, g.label[:8]) for g in r.new_groups[:8]] or [(0, r.closed, r.labelled, r.label[:8])] * min(r.groups, 8)
        self.owner = 0
        me = self.add(p, r.team, r.mine)
        self.owner = me.id
        if self.groups:
            me.group = next((i for i, g in enumerate(self.groups, 1) if r.label and g[3] == r.label[:8]), 1)
        self.put([*r.inside, *r.search, *r.outside], me.id, (*INSIDE, *SEARCH, *OUTSIDE))

    def put(self, attrs, by, allowed):
        """keeps these data; the ones that were taken, as shapes"""
        out = []
        for a in attrs:
            if a.id in allowed:
                self.data[a.id] = attr(a), now(), by
                out.append(a.id)
        return [self.attr(i) for i in dict.fromkeys(out)]

    def attr(self, i, inside=True):
        data, date, by = self.data[i]
        return write("Attr", id=i, data=data, **({"date": date, "member": by} if inside else {}))

    # ---- who is in it
    def add(self, p, team, attrs, blocked=()):
        slot = min(set(range(1, self.slots + 1)) - {i >> 4 for i in self.members})
        turn = self.turn[slot] = self.turn.get(slot, 0) % 15 + 1                 # a number is not given again at once
        m = Member(p, slot << 4 | turn, team & 255, attrs, blocked)
        self.members[m.id], p.room = m, self
        return m

    def of(self, p):
        return next((m for m in self.members.values() if m.p is p), None)

    def taken(self):
        return sum(1 << (i >> 4) - 1 for i in self.members)

    def live_flags(self):
        return self.flags | (FULL if len(self.members) >= self.slots else 0)

    def counts(self):
        """how many places, open to all and behind the password"""
        all_, private, at = (1 << self.slots) - 1, 0, 0
        private = self.password_slots & all_
        if not private:
            for slots, closed, _, _ in self.groups:
                here = (1 << min(slots or self.slots, MOST_SLOTS)) - 1 << at & all_
                private |= here if closed else 0
                at = min(at + (slots or self.slots), self.slots)          # a group may say any size: never a number with four billion digits
        taken, count = self.taken(), lambda mask: bin(mask).count("1")
        return {"open": count(all_ & ~private), "private": count(private), "open_free": count(all_ & ~private & ~taken), "private_free": count(private & ~taken)}

    def common(self):
        groups = [write("Group", id=i, closed=g[1], labelled=g[2], label=g[3], slots=g[0], members=sum(m.group == i for m in self.members.values()))
                  for i, g in enumerate(self.groups, 1)]
        return dict(self.counts(), slots=self.slots, world=self.world, lobby=self.lobby, id=self.id, password_slots=self.password_slots, taken=self.taken(),
                    groups=groups, flags=self.live_flags())

    def inside(self, me):
        room = write("Room", attrs=[self.attr(i) for i in INSIDE if i in self.data], **self.common())
        return write("Inside", room=room, members=[m.shape(self) for _, m in sorted(self.members.items())], me=me.id, owner=self.owner)

    def outside(self, wanted):
        want = lambda i: not wanted or i in wanted  # noqa: E731
        o = self.members[self.owner]
        return write("RoomOutside", members=len(self.members), numbers=[write("Number", id=i, value=v) for i, v in sorted(self.numbers.items()) if want(i)],
                     search=[self.attr(i, False) for i in SEARCH if i in self.data and want(i)], outside=[self.attr(i, False) for i in OUTSIDE if i in self.data and want(i)],
                     owner=o.p.name, owner_number=int(o.p.base), owner_platform=PS4, **self.common())

    # ---- telling the others
    def tell(self, but, event, cause, **what):
        for m in list(self.members.values()):
            if m.p is not but:
                m.p.send_notice(N_ROOM, write("RoomEvent", context=m.p.context, room=self.id, event=event, cause=cause, **what))

    def remove(self, m, cause):
        del self.members[m.id]
        m.p.room = None
        if not self.members:
            return self.net.rooms.pop(self.id, None)
        if self.owner == m.id:                    # the one who has been in it longest goes on
            self.owner = min(self.members.values(), key=lambda x: x.joined).id
        self.tell(None, LEFT, cause, member=write("Member", name=m.p.name, id=m.id, number=int(m.p.base), platform=PS4))


class Rooms(asyncio.DatagramProtocol):
    def __init__(self, net):
        self.net, self.rooms, self.next, self.places, self.users, self.udp = net, {}, 1, {}, {}, None
        self.commands = {100: (self.start, "Context"), 101: (self.create, "NewRoom"), 102: (self.join, "JoinRoom"), 103: (self.leave, "LeaveRoom"),
                         104: (self.search, "Search"), 105: (self.address, "AskAddress"), 106: (self.stop, "Context"), 107: (self.set_user, "SetUser"),
                         108: (self.set_inside, "SetInside"), 109: (self.set_outside, "SetOutside"), 110: (self.kick, "Kick"), 111: (self.worlds, "Context"),
                         112: (self.list, "AskRooms"), 113: (self.list_users, "AskUsers"), 114: (self.list_members, "RoomDone"), 115: (self.say, "SayInRoom"),
                         116: (self.set_member, "SetMember")}

    def answer(self, p, command, body):
        do, shape = self.commands[command]
        out = do(p, read(shape, unblob(body)))
        return b"" if out is None else blob(out)

    def over(self, p):
        """this shadPS4 is gone"""
        if p.room:
            p.room.remove(p.room.of(p), BY_LEAVING)
        self.places.pop(p.base, None), self.users.pop((p.title, p.base), None)

    # ---- where an emulator is reached from outside
    def connection_made(self, transport):
        self.udp = transport

    def datagram_received(self, data, addr):
        if len(data) != 27 or data[:6] != WHERE or data[6] != 1 or self.net.slow_down("udp " + addr[0], 240):
            return
        name = data[7:23].split(b"\0")[0].decode("ascii", "replace")
        base = self.net.store.find(name)
        p = self.net.sessions.get(base)
        if p and p.address == addr[0]:            # anybody can write any name in there: it counts only from where that player signed in
            self.places[base] = addr[:2]
        self.udp.sendto(WHERE + socket.inet_aton(addr[0]) + struct.pack(">H", addr[1]), addr)

    def place_of(self, p):
        return self.places.get(p.base) or (p.address, 0)

    # ---- commands
    def start(self, p, r):
        p.context = r.context

    def stop(self, p, r):
        if p.room:
            p.room.remove(p.room.of(p), BY_LEAVING)
        p.context = 0

    def mine(self, p, number):
        room = p.room
        if not room or room.id != number:
            raise No(ROOM_MISSING)
        return room, room.of(p)

    def create(self, p, r):
        if self.net.slow_down("room " + p.base, 30):
            raise No(TOO_SOON)
        old, p.room = p.room, None
        try:
            room = Room(self, self.next, p, r)
        except No:
            p.room = old
            raise
        if old:                                   # the game went on without saying so
            old.remove(old.of(p), BY_LEAVING)
            p.room = room
        self.next += 1
        self.rooms[room.id] = room
        me = room.members[room.owner]
        return write("RoomMade", id=room.id, world=room.world, lobby=room.lobby, member=me.id, slots=room.slots, flags=room.live_flags(), members=1, details=room.inside(me))

    def join(self, p, r):
        room = self.rooms.get(r.room)
        if not room or room.title != p.title:
            raise No(ROOM_MISSING)
        if room.of(p):
            raise No(ALREADY_IN_ROOM)
        me, blocked = {p.base, p.name.lower()}, {*map(str, r.blocked_numbers), *(n.lower() for n in r.blocked_names)}
        if room.allowed and not me & room.allowed or me & room.blocked \
                or any(me & m.blocked or {m.p.base, m.p.name.lower()} & blocked for m in room.members.values()):
            raise No(BLOCKED)
        if len(room.members) >= room.slots:
            raise No(ROOM_FULL)
        for a in r.mine[:1]:
            attr(a)
        if p.room:
            p.room.remove(p.room.of(p), BY_LEAVING)
        m = room.add(p, r.team, r.mine, blocked)
        room.tell(p, JOINED, BY_SERVER, member=m.shape(room))
        return write("RoomJoined", id=room.id, member=m.id, slots=room.slots, flags=room.live_flags(), members=len(room.members), details=room.inside(m))

    def leave(self, p, r):
        room, m = self.mine(p, r.room)
        room.remove(m, BY_LEAVING)
        return write("RoomDone", room=room.id)

    def kick(self, p, r):
        room, m = self.mine(p, r.room)
        if room.owner != m.id:
            raise No(UNAUTHORIZED)
        if r.member in (0, m.id):
            raise No(INVALID_INPUT)
        other = room.members.get(r.member)
        if not other:
            raise No(NOT_FOUND)
        if r.block:
            room.blocked.add(other.p.base)
        other.p.send_notice(N_ROOM, write("RoomEvent", context=other.p.context, room=room.id, event=KICKED, cause=BY_KICK, error=KICKED_ERROR))
        room.remove(other, BY_KICK)
        return write("RoomDone", room=room.id)

    def worlds(self, p, r):
        all_ = {1: [0, 0]}
        for room in self.rooms.values():
            if room.title == p.title and room.world:
                w = all_.setdefault(room.world, [0, 0])
                w[0], w[1] = w[0] + 1, w[1] + len(room.members)
        return write("Worlds", worlds=[write("World", id=i, rooms=a, in_rooms=b) for i, (a, b) in sorted(all_.items())])

    def search(self, p, r):
        def fits(room):
            if room.title != p.title or room.flags & HIDDEN or (room.world != r.world if r.world else not r.lobby or room.lobby != r.lobby):
                return False
            if (room.live_flags() ^ r.flags) & r.filter & ~NAT:
                return False
            for t in r.numbers:
                if t.id and not (t.id in NUMBERS and t.how in TESTS and TESTS[t.how](room.numbers.get(t.id, 0), t.value)):
                    return False
            for t in r.datas:
                same = room.data.get(t.id, (b"",))[0] == t.data
                if t.id and (t.id not in SEARCH or same != (t.how == 1)):
                    return False
            return True
        found, first = [x for x in self.rooms.values() if fits(x)], max(r.first, 1)
        page = found[first - 1:][:min(r.count or MOST_FOUND, MOST_FOUND)]
        return write("RoomsFound", rooms=[x.outside(r.wanted) for x in page], first=first, total=len(found), count=len(page))

    def list(self, p, r):
        rooms = (self.rooms.get(i) for i in r.rooms[:MOST_FOUND])
        return write("Rooms", rooms=[x.outside(r.wanted) for x in rooms if x and x.title == p.title])

    def list_members(self, p, r):
        room = self.rooms.get(r.room)
        if not room or room.title != p.title:
            raise No(NOT_FOUND)
        return write("Members", members=[write("MemberOutside", name=m.p.name, id=m.id, number=int(m.p.base), platform=PS4, joined=m.joined, role=2 if m.id == room.owner else 1)
                                         for _, m in sorted(room.members.items())])

    def address(self, p, r):
        other = self.net.sessions.get(self.net.store.find(r.name))
        if not other or other.title != p.title or self.net.store.blocked(p.base, other.base):
            raise No(NOT_FOUND)
        address, port = self.place_of(other)
        m = other.room and other.room.of(other)
        return write("Address", name=other.name, address=address, port=port, member=m.id if m else 0)

    def set_user(self, p, r):
        if sum(len(a.data) for a in r.attrs) > MOST_USER_DATA:
            raise No(TOO_LARGE)
        self.users[p.title, p.base] = [(a.id, a.data) for a in r.attrs[:16]]
        return b""

    def list_users(self, p, r):
        out = []
        for name in r.names[:64]:
            base = self.net.store.find(name)
            other = self.net.sessions.get(base)
            there = other and other.title == p.title
            out.append(write("User", name=name, number=int(base) if there else 0, platform=PS4 if there else 0,
                             attrs=[write("Attr", id=i, data=d) for i, d in self.users.get((p.title, base), ()) if not r.wanted or i in r.wanted]))
        return write("Users", users=out)

    def set_inside(self, p, r):
        room, m = self.mine(p, r.room)
        for a in r.attrs:
            attr(a)
        which = r.filter & ~FULL
        room.flags = room.flags & ~which | r.flags & which
        if r.masked:
            room.password_slots = r.password_slots
        room.tell(p, ROOM_DATA, BY_SERVER, attrs=room.put(r.attrs, m.id, INSIDE), flags=room.live_flags(), masked=r.masked, password_slots=r.password_slots if r.masked else 0)
        return write("RoomDone", room=room.id)

    def set_outside(self, p, r):
        room, m = self.mine(p, r.room)
        for a in (*r.search, *r.outside):
            attr(a)
        room.numbers.update({a.id: a.value for a in r.numbers if a.id in NUMBERS})
        room.put([*r.search, *r.outside], m.id, (*SEARCH, *OUTSIDE))
        return write("RoomDone", room=room.id)

    def set_member(self, p, r):
        room, me = self.mine(p, r.room)
        m = room.members.get(r.member or me.id)
        if not m:
            raise No(ROOM_MISSING)
        if m is not me and room.owner != me.id:
            raise No(UNAUTHORIZED)
        for a in r.attrs:
            attr(a)
        which = r.filter & ~OWNER
        m.team, m.flags = r.team & 255, m.flags & ~which | r.flags & which
        for a in r.attrs:
            if a.id == MINE:
                m.data, m.date = (a.id, a.data), now()
        room.tell(p, MEMBER_DATA, BY_SERVER, member=m.shape(room))
        return write("RoomDone", room=room.id)

    def say(self, p, r):
        room, me = self.mine(p, r.room)
        if r.cast not in (ALL, ONE, SEVERAL) or r.cast == ONE and not r.to:
            raise No(INVALID_INPUT)
        if len(r.data) > MOST_DATA * 2:
            raise No(TOO_LARGE)
        ids = list(room.members) if r.cast == ALL else r.to[:1] if r.cast == ONE else dict.fromkeys(r.to)
        to = [room.members[i] for i in ids if i in room.members and i != me.id]
        if not to and r.cast != ALL:
            raise No(NOT_FOUND)
        for m in to:
            m.p.send_notice(N_MESSAGE, write("RoomMessage", context=m.p.context, room=room.id, member=me.id, event=SAID, cast=r.cast, to=[x.id for x in to],
                                             name=p.name, number=int(p.base), platform=PS4, data=r.data))
        return write("RoomDone", room=room.id)
