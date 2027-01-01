"""The packets' contents in shadPS4's own network language: protobuf, in the shapes that shadPS4 and this server exchange (shadnet.py).

A shape is a line of words, "name:kind", numbered from 1 in their order. Kinds: u whole number, i whole number with a sign, y yes or no,
t text, b bytes, or the name of another shape. A * before the name: any number of them, a list. What is missing is 0, "" or an empty list."""
import struct
from types import SimpleNamespace

MOST_IN_A_LIST = 4096


class Broken(ValueError):
    """These bytes are not what they say they are."""


def number(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def take_number(data, at):
    n = shift = 0
    while True:
        if at >= len(data) or shift > 63:
            raise Broken("number")
        b = data[at]
        at += 1
        n |= (b & 127) << shift
        shift += 7
        if b < 128:
            return n & (1 << 64) - 1, at


def parts(data):
    """(field's number, whole number or bytes) one after the other"""
    at = 0
    while at < len(data):
        tag, at = take_number(data, at)
        kind = tag & 7
        if kind == 0:
            value, at = take_number(data, at)
        else:
            size, at = take_number(data, at) if kind == 2 else ({1: 8, 5: 4}.get(kind, -1), at)
            if size < 0 or at + size > len(data):
                raise Broken("field")
            value, at = bytes(data[at:at + size]), at + size
        yield tag >> 3, value


def blob(data):
    return struct.pack("<I", len(data)) + data


def unblob(body, more=False):
    """the message behind its length; more: (message, what comes after it)"""
    size = struct.unpack_from("<I", body)[0] if len(body) >= 4 else -1
    if size < 0 or size > len(body) - 4 or size != len(body) - 4 and not more:
        raise Broken("size")
    return (body[4:4 + size], body[4 + size:]) if more else body[4:]


SHAPES = {name: [(word.lstrip("*").partition(":")[0], word.partition(":")[2], word[0] == "*") for word in words.split()] for name, words in {
    # signing in and friends
    "Login": "name:t password:t token:t title:t title_name:t hidden:y",
    "Friend": "name:t online:y presence:b",
    "LoginReply": "picture:t number:u *friends:Friend *asked:t *asking:t *blocked:t",
    "NewLogin": "name:t password:t picture:t mail:t secret:t",
    "Name": "name:t",
    "Yes": "yes:y",
    "Features": "lobbies:y trophies:y",
    "Token": "token:t number:u name:t",
    "Found": "number:u name:t",
    "AskCode": "client:t scope:t",
    "Code": "code:t seconds:u",
    "Query": "name:t",
    "Status": "name:t online:y time:u",
    "Rejected": "reason:u why:t version:t",
    # score boards
    "Board": "ranks:u force:u ascending:u data_ranks:u data_size:u",
    "RecordScore": "board:u character:i score:i comment:t info:b seen:u",
    "RecordData": "board:u character:i score:i",
    "ScoreData": "board:u name:t character:i",
    "ScoreDataOf": "board:u number:i character:i",
    "ScoreRange": "board:u first:u count:u comments:y infos:y",
    "ByName": "name:t character:i",
    "ByNumber": "number:i character:i",
    "ScoresByName": "board:u *who:ByName comments:y infos:y",
    "ScoresByNumber": "board:u *who:ByNumber comments:y infos:y",
    "ScoresOfFriends": "board:u me:y count:u comments:y infos:y first:u",
    "Rank": "name:t character:i rank:u score:i data:y date:u number:i shared:u",
    "Info": "info:b",
    "Scores": "*ranks:Rank *comments:t *infos:Info sorted:u total:u hits:u",
    # trophies
    "Trophy": "trophy:i time:u",
    "Trophies": "*all:Trophy",
    # a title's numbers and files kept for a player ("title user storage") and the title's own files
    "Variable": "owner:t there:y value:i old:i date:u author:t owner_number:i author_number:i",
    "Variables": "*all:Variable total:u",
    "Status_": "owner:t there:y date:u author:t size:u info:b owner_number:i author_number:i",
    "Statuses": "*all:Status_ total:u",
    "SetVariables": "owner:t *slots:i *values:i owner_number:i virtual:t",
    "GetVariables": "owner:t *slots:i owner_number:i virtual:t",
    "AddVariable": "owner:t slot:i value:i owner_number:i virtual:t by_author:y author_number:i by_date:y date:u author:t",
    "TryVariable": "owner:t owner_number:i virtual:t slot:i how:i value:i compares:y compare:i by_author:y author_number:i by_date:y date:u author:t",
    "VariablesOfUsers": "slot:i *numbers:i *virtuals:t *names:t",
    "OfFriends": "slot:i me:y count:u order:i first:u",
    "DropVariables": "owner:t virtual:t *slots:i owner_number:i",
    "SetData": "owner:t slot:i data:b info:b owner_number:i virtual:t by_author:y author_number:i by_date:y date:u author:t",
    "GetData": "owner:t slot:i owner_number:i virtual:t",
    "Data": "status:Status_ data:b",
    "DataOfUsers": "slot:i *names:t *virtuals:t *numbers:i",
    "AskFile": "slot:i from_there:y first:u to_there:y last:u if_there:y how:i date:u",
    "File": "how:i date:u size:u data:b",
    # lobbies of other games
    "Attr": "id:u data:b date:u member:u",
    "Number": "id:u value:u",
    "Group": "id:u closed:y labelled:y label:b slots:u members:u",
    "NewGroup": "slots:u labelled:y label:b closed:y",
    "Room": "open:u private:u open_free:u private_free:u slots:u server:u world:u lobby:u id:u password_slots:u taken:u *groups:Group flags:u *attrs:Attr",
    "Member": "name:t id:u team:u owner:y group:Group *attrs:Attr joined:u nat:u flags:u address:t port:u group_id:u number:u platform:u",
    "Inside": "room:Room *members:Member me:u owner:u",
    "Context": "context:u",
    "NewRoom": "request:u slots:u team:u world:u lobby:u flags:u groups:u allowed:u blocked:u attrs:u *numbers:Number *search:Attr *outside:Attr *mine:Attr labelled:y "
               "closed:y sig:u sig_flag:u sig_main:u *inside:Attr by_number:u *allowed_names:t *blocked_names:t *allowed_numbers:u *blocked_numbers:u *new_groups:NewGroup "
               "password:b masked:y password_slots:u label:b",
    "RoomMade": "id:u server:u world:u lobby:u member:u slots:u flags:u members:u details:Inside",
    "JoinRoom": "room:u request:u team:u flags:u blocked:u *mine:Attr closed:y labelled:y by_number:u *blocked_names:t *blocked_numbers:u",
    "RoomJoined": "id:u member:u slots:u flags:u members:u details:Inside",
    "LeaveRoom": "room:u request:u",
    "RoomDone": "room:u",
    "AskAddress": "name:t",
    "Address": "name:t address:t port:u member:u",
    "SetInside": "request:u room:u filter:u flags:u *attrs:Attr masked:y password_slots:u",
    "SetMember": "request:u room:u member:u team:u filter:u flags:u *attrs:Attr",
    "SetOutside": "request:u room:u *numbers:Number *search:Attr *outside:Attr",
    "Kick": "room:u request:u member:u block:u",
    "NumberTest": "how:u id:u value:u",
    "DataTest": "how:u id:u data:b",
    "Search": "world:u lobby:u first:u count:u filter:u flags:u *numbers:NumberTest *datas:DataTest *wanted:u",
    "RoomOutside": "slots:u members:u flags:u server:u world:u lobby:u id:u password_slots:u taken:u open:u private:u open_free:u private_free:u *groups:Group "
                   "*numbers:Number *search:Attr *outside:Attr owner:t owner_number:u owner_platform:u",
    "RoomsFound": "*rooms:RoomOutside first:u total:u count:u",
    "AskRooms": "*rooms:u *wanted:u",
    "Rooms": "*rooms:RoomOutside",
    "MemberOutside": "name:t id:u number:u platform:u joined:u role:u",
    "Members": "*members:MemberOutside",
    "User": "name:t number:u platform:u *attrs:Attr",
    "SetUser": "server:u *attrs:Attr",
    "AskUsers": "*names:t *wanted:u option:i",
    "Users": "*users:User",
    "World": "id:u lobbies:u most:u in_lobbies:u rooms:u in_rooms:u",
    "Worlds": "*worlds:World",
    "RoomEvent": "context:u room:u event:u cause:u error:i member:Member *attrs:Attr flags:u masked:y password_slots:u",
    "SayInRoom": "room:u cast:u *to:u data:b option:i",
    "RoomMessage": "context:u room:u member:u event:u cast:u *to:u name:t number:u platform:u data:b",
}.items()}
EMPTY = {"u": 0, "i": 0, "y": False, "t": "", "b": b""}


def value(kind, v):
    """what the bytes or the number of one field mean"""
    if kind in "tb" or kind in SHAPES:
        if not isinstance(v, bytes):
            raise Broken("kind")
        try:
            return v.decode("utf-8") if kind == "t" else v if kind == "b" else read(kind, v)
        except UnicodeDecodeError:
            raise Broken("text")
    if not isinstance(v, int):
        raise Broken("kind")
    return bool(v) if kind == "y" else v - (1 << 64) if kind == "i" and v >> 63 else v


def read(shape, data):
    """the message as an object with the shape's names"""
    shape = SHAPES[shape]
    got = SimpleNamespace(**{name: [] if many else EMPTY.get(kind) for name, kind, many in shape})
    for at, v in parts(data):
        if not 1 <= at <= len(shape):
            continue                              # of a newer shadPS4
        name, kind, many = shape[at - 1]
        if not many:
            setattr(got, name, value(kind, v))
            continue
        out = getattr(got, name)
        if kind in "uiy" and isinstance(v, bytes):        # numbers of a list can come in one piece
            i = 0
            while i < len(v):
                n, i = take_number(v, i)
                out.append(value(kind, n))
        else:
            out.append(value(kind, v))
        if len(out) > MOST_IN_A_LIST:
            raise Broken("list")
    return got


def field(at, kind, v, always):
    if kind in "uiy":
        return number(at << 3) + number(int(v) & (1 << 64) - 1) if v or always else b""
    v = v if isinstance(v, bytes) else v.encode("utf-8")
    return number(at << 3 | 2) + number(len(v)) + v if v or always or kind in SHAPES else b""


def write(shape, **given):
    """the message's bytes; a shape within a shape is given as bytes that write() has made"""
    out = b""
    for at, (name, kind, many) in enumerate(SHAPES[shape], 1):
        v = given.pop(name, None)
        if v is None:
            continue
        out += b"".join(field(at, kind, x, True) for x in v) if many else field(at, kind, v, False)
    if given:
        raise TypeError("%s has no %s" % (shape, ", ".join(given)))
    return out
