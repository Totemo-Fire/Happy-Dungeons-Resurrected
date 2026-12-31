"""Reply structures of libSceNpMatching2 as Happy Dungeons v1.15 reads them, laid out here so the client stays small.

A reply is one block of bytes. Pointer fields hold the offset of their target inside the block (0 = null). The client
(online_lobby_client.c in the patch, table SHAPES) knows every structure below: it checks each offset, count and list, and only then
turns the offsets into pointers, so nothing in a reply can point outside it. An object must be used by one pointer
only (the client refuses a second one), so things the real library shares are written twice.
Layouts: shadPS4 np_types2.h; offsets checked against the game's readers (0x8cdf30, 0x8cf360, 0x8ddf00, 0x8d5b40).
"""
import struct

# shape numbers, the same as in online_lobby_client.c
NONE, JOIN_A, JOIN, SEARCH, EXT_LIST, LEAVE, MEMBER_UPDATE_A, OWNER_UPDATE, ROOM_UPDATE, ROOM_DATA_UPDATE = range(10)


class Block:
    def __init__(self):
        self.b = bytearray()

    def add(self, size):
        self.b += bytes(-len(self.b) % 8)
        at = len(self.b)
        self.b += bytes(size)
        return at

    def put(self, at, fmt, *values):
        struct.pack_into("<" + fmt, self.b, at, *values)


def _data(b, data):
    if not data:
        return 0
    at = b.add(len(data))
    b.b[at:at + len(data)] = data
    return at


def _array(b, at, field, count, size, fill):
    """pointer at `field`, count at field + 8"""
    if not count:
        return
    arr = b.add(count * size)
    b.put(at + field, "QQ", arr, count)
    for i in range(count):
        fill(arr + i * size, i)


def _bins(b, at, field, bins):
    items = list(bins.items())
    _array(b, at, field, len(items), 24,
           lambda e, i: b.put(e, "H6xQQ", items[i][0], _data(b, items[i][1]), len(items[i][1])))


def _group(b, e, room, i):
    g = room.groups[i]
    b.put(e, "BBBx8sII", i + 1, g.has_password, g.has_label, g.label, g.slots, room.group_members(i + 1))


def _room_bin(b, e, room, attr_id):
    tick, member, data = room.internal[attr_id]
    b.put(e, "QH6xH6xQQ", tick, member, attr_id, _data(b, data), len(data))


def room_internal(b, room):
    at = b.add(0x58)
    used = len(room.members)
    b.put(at, "HHHHHHIQQQQ", room.max_slot, 0, max(0, room.max_slot - used), 0, room.max_slot, 1, room.world,
          room.lobby, room.id, room.password_slots, room.slot_mask())
    _array(b, at, 0x30, len(room.groups), 20, lambda e, i: _group(b, e, room, i))
    b.put(at + 0x40, "I", room.live_flags())
    ids = list(room.internal)
    _array(b, at, 0x48, len(ids), 40, lambda e, i: _room_bin(b, e, room, ids[i]))
    return at


def member(b, room, m, viewer, old_style=False):
    """One member, for the console `viewer`. The entries of its own players carry the names their game knows them by."""
    at = b.add(0x58)
    name = (m.own_name if m.player is viewer else m.name).encode("ascii", "replace")[:16]
    if old_style:                                             # OrbisNpId: online ID first
        b.put(at + 8, "Q16s", m.tick, name)
    else:                                                     # account ID, platform 3 (PS4), online ID
        b.put(at + 8, "QQi4x16s", m.tick, m.account, 3, name)
    b.put(at + 0x38, "HBBI", m.id, m.team, 2, m.flags | (0x80000000 if room.owner is m else 0))
    if m.group:
        g = b.add(20)
        b.put(at + 0x40, "Q", g)
        _group(b, g, room, m.group - 1)
    ids = list(m.bins)
    _array(b, at, 0x48, len(ids), 32,
           lambda e, i: b.put(e, "QH6xQQ", m.bins[ids[i]][0], ids[i], _data(b, m.bins[ids[i]][1]),
                              len(m.bins[ids[i]][1])))
    return at


def join(room, me, old_style=False):
    """the answer to the member `me`"""
    b, viewer = Block(), me.player
    at = b.add(0x28)
    b.put(at, "Q", room_internal(b, room))
    prev = at + 8
    for m in room.members:
        e = member(b, room, m, viewer, old_style)
        b.put(prev, "Q", e)
        prev = e
    b.put(at + 0x10, "Q", len(room.members))
    b.put(at + 0x18, "Q", member(b, room, me, viewer, old_style))
    b.put(at + 0x20, "Q", member(b, room, room.owner, viewer, old_style))
    return bytes(b.b)


def _room_external(b, room, wanted):
    at = b.add(168)
    want = (lambda i: i in wanted) if wanted else (lambda i: True)
    used = len(room.members)
    b.put(at + 8, "HHIH2xIQQQQHHHHQi4x16s", room.max_slot, used, room.live_flags(), 1, room.world, room.lobby, room.id,
          room.password_slots, room.slot_mask(), room.max_slot, 0, max(0, room.max_slot - used), 0,
          room.owner.account, 3, room.owner.name.encode("ascii", "replace")[:16])
    _array(b, at, 104, len(room.groups), 12,
           lambda e, i: b.put(e, "BB2xII", i + 1, room.groups[i].has_password, room.groups[i].slots,
                              room.group_members(i + 1)))
    ints = [(i, v) for i, v in room.ext_int.items() if want(i)]
    _array(b, at, 120, len(ints), 8, lambda e, i: b.put(e, "H2xI", *ints[i]))
    _bins(b, at, 136, {i: v for i, v in room.ext_search_bin.items() if want(i)})
    _bins(b, at, 152, {i: v for i, v in room.ext_bin.items() if want(i)})
    return at


def _rooms(b, first, rooms, wanted):
    prev = first
    for room in rooms:
        e = _room_external(b, room, wanted)
        b.put(prev, "Q", e)
        prev = e


def search(rooms, start, total, wanted):
    b = Block()
    at = b.add(24)
    b.put(at, "III", start, total, len(rooms))
    _rooms(b, at + 16, rooms, wanted)
    return bytes(b.b)


def ext_list(rooms, wanted):
    b = Block()
    at = b.add(16)
    b.put(at + 8, "Q", len(rooms))
    _rooms(b, at, rooms, wanted)
    return bytes(b.b)


def leave(room_id):
    return struct.pack("<Q", room_id)


def member_update(room, m, viewer, cause):
    b = Block()
    at = b.add(0x28)
    b.put(at, "QB", member(b, room, m, viewer), cause)
    return bytes(b.b)


def owner_update(old, new):
    return struct.pack("<HH4xQ24x", old, new, 0)


def room_update(cause, error=0):
    return struct.pack("<B3xi24x", cause, error)


def room_data_update(room, old_flags, changed):
    b = Block()
    at = b.add(0x48)
    b.put(at, "Q", room_internal(b, room))
    if old_flags != room.live_flags():
        for field, value in ((8, room.live_flags()), (16, old_flags)):
            f = b.add(8)
            b.put(f, "I", value)
            b.put(at + field, "Q", f)

    def one(e, i):
        r = b.add(40)
        _room_bin(b, r, room, changed[i])
        b.put(e, "Q", r)
    _array(b, at, 0x38, len(changed), 8, one)
    return bytes(b.b)
