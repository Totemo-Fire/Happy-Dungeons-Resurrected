"""The online edition of the v1.15 patch (build_patches.py --online).

It differs from the offline edition only by the lines made here: eight C files (online_account.c, sign_in_with_shadps4.c, find_server_by_name.c, online_lobby_client.c, join_a_friend.c, jewels_kept_by_server.c,
saves_kept_by_server.c, events_from_server.c) in the bodies of unused functions, the exact numbers of same_on_every_cpu.py, the import stubs that lead to them, and one line with the server's address and
the player's key, or nearly empty for shadPS4's own login (part "online": switched off, the patch plays offline). The patch maker page writes that
line itself, with config() below as the reference."""
import hashlib
import ipaddress
import json
import os
import re
import struct
import compiled_parts
import same_on_every_cpu

# Raise it when a patch changes what co-op simulates: the server lets only players with the same number meet.
LOGIN = "shadps4"             # --online=shadps4: the player is shadPS4's own login (sign_in_with_shadps4.c)
ONLINE_VERSION = 3
MAGIC = 0x314E4F48
# Unused functions, found with unreached.py; no branch, call or pointer leads into them.
CAVE_A, CAVE_A_END = 0x93E000, 0x941000       # online_lobby_client.c.
CAVE_B, CAVE_B_END = 0x941000, 0x943680       # the config line, online_account.c, sign_in_with_shadps4.c, join_a_friend.c
CONFIG, CONFIG_SIZE, HOST_SIZE = CAVE_B, 160, 80
CAVE_C, CAVE_C_END = 0x939000, 0x93B000       # jumps, then saves_kept_by_server.c, events_from_server.c; only other unused functions call into it
KEPT_JUMPS = {"sv_data": CAVE_C, "ev_done": CAVE_C + 8, "ev_has_data": CAVE_C + 16}        # for code that is built before them
# Two jumps at the end of cave B: the Happy Jewels sites are written before jewels_kept_by_server.c is built.
SOLO, SOLO_ON = CAVE_B_END - 32, b"SOLO"          # the line of the part "solo" (online_config.h mo_solo)
JEWEL_JUMPS = {"jw_fetch": CAVE_B_END - 16, "jw_parse": CAVE_B_END - 8}
# and two for sign_in_with_shadps4.c, which is built after the files that call it
LOGIN_JUMPS = {"sp_who": CAVE_B_END - 48, "sp_key": CAVE_B_END - 40}
PART = ("online", "Online 4/4: online play (v1.15)",
        "Connects to the online server at the address in this part, so that players can meet in quest lobbies. This part "
        "holds the key of one player's account: do not share this file. Turn off to play offline.")
LOGIN_NOTE = ("Plays online with the shadNet login of shadPS4's user manager, on the server in shadPS4's network settings. "
              "Nothing about the player or the server is in this file. Turn off to play offline.")
SOLO_PART = ("solo", "Offline lobby when the server cannot be reached",
             "Off by default. Without it lobbies only open while the game is connected to the online server; otherwise the "
             "game says that a network error has occurred. With it the game then opens a lobby on this console, where you play alone.")
PARTS = (PART, SOLO_PART)
# names and notes that the parts of the offline edition have in this one
NAMES = {"core": ("Online 1/4: title screen, saves and settings (v1.15)",
                  "Always needed. Skips the end-of-service screen, applies the volume and brightness from your save, "
                  "and lets the online server keep your saves and Happy Jewels and choose the events."),
         "signin": ("Online 2/4: sign-in without PSN (v1.15)", None),
         "lobby": ("Online 3/4: lobbies without PSN (v1.15)", "Always needed for online play. Leads the game's lobby calls to the online part instead of PSN.")}


def named(parts, login=False):
    """the parts of the online edition, from those of the offline one. login: the player is shadPS4's. Happy Jewels are no part of their own here, they are in "core":
    without them the game would ask the PlayStation Store, and with "online" off they still have to work"""
    return tuple((k, NAMES[k][0], NAMES[k][1] or note) if k in NAMES else (k, name, note) for k, name, note in parts if k != "jewels") + (
        (PART[0], PART[1], LOGIN_NOTE) if login else PART, SOLO_PART)


IMPORTS = {
    "p_socket": 0x1DA5D70, "p_bind": 0x1DA5C90, "p_connect": 0x1DA5CB0, "p_sendto": 0x1DA5D40, "p_recvfrom": 0x1DA5D10,
    "p_send": 0x1DA5D30, "p_recv": 0x1DA5D00, "p_setsockopt": 0x1DA5D50, "p_getsockname": 0x1DA5CD0, "p_close": 0x1DA5CA0,
    "p_errno": 0x1DA6340, "clk_gettime": 0x1DA5AF0, "k_usleep": 0x1DA5290, "k_thread": 0x1DA5310, "k_open": 0x1DA6BE0, "k_read": 0x1DA6BF0, "k_write": 0x1DA6C00, "k_close": 0x1DA6BC0, "hd_delivery": 0x5071F18, "hd_malloc": 0x1DA5D90,
    "hd_free": 0x1DA4F30, "u_list": 0x1DA5A50, "u_initial": 0x1DA5A40, "d_init": 0x1DA6C40, "d_open": 0x1DA6C50,
    "d_status": 0x1DA67E0, "d_term": 0x1DA67D0, "sha_h": 0x1E0E500, "sha_k": 0x1E0E540, "hd_lobbyver": 0x4FBC8D8, "memcpy": 0x1DA4F40, "memset": 0x1DA4F00,
    # the web library, for a server given by its name (find_server_by_name.c)
    "psn_libs": 0x4FBC860, "h_template": 0x1DA65E0, "h_nonblock": 0x1DA6680, "h_epoll": 0x1DA65C0, "h_connection": 0x1DA65B0, "h_request": 0x1DA65D0,
    "h_set_epoll": 0x1DA6670, "h_send": 0x1DA6660, "h_wait": 0x1DA66A0, "h_status": 0x1DA6640, "h_read": 0x1DA6650, "h_unset_epoll": 0x1DA6690,
    "w_request": 0x1DA5570, "w_send": 0x1DA5590, "w_read": 0x1DA63B0, "w_delete": 0x1DA5580,      # the web API, for shadPS4's login (sign_in_with_shadps4.c)
    "h_del_request": 0x1DA6600, "h_del_epoll": 0x1DA6620, "h_del_connection": 0x1DA65F0, "h_del_template": 0x1DA6610,
}
STATUS_STUB, EVENT_STUB, SESSION_DATA = 0x1DA5490, 0x1DA54A0, 0xE31740
# imports whose stub leads to our own code: the real function is called through the import table
REAL = {"got_status": STATUS_STUB, "got_event": EVENT_STUB, "got_account": 0x1DA5840, "got_name": 0x1DA5860, "got_web_user": 0x1DA59A0,
        "got_invite_init": 0x1DA6510, "got_invite_open": 0x1DA6520, "got_invite_status": 0x1DA6540, "got_invite_term": 0x1DA6530}
# In Room_SetSessionNameAttr (0x8cb530), which runs once the lobby's PSN session is made: number 0x51 of the lobby = "the session has a name".
# Every search asks for 0x51 = 1. Patch 10 answers "made" without a name, so no lobby could be found.
LOBBY_OPEN = 0x8CB734
# stub -> (function, note, part). The first group replaces routes of the offline edition.
ROUTES = {
    0x1DA6C60: ("mo_create_join_room", "sceNpMatching2CreateJoinRoomA (online server, else our own room)", "lobby"),
    0x1DA58C0: ("mo_destroy_ctx", "sceNpMatching2DestroyContext (online: out of the lobby)", "lobby"),
    0x1DA6CA0: ("mo_room_ext_list", "sceNpMatching2GetRoomDataExternalList (online)", "lobby"),
    0x1DA6CB0: ("mo_get_room_internal", "sceNpMatching2GetRoomDataInternal (online)", "lobby"),
    0x1DA6D20: ("mo_join_room", "sceNpMatching2JoinRoomA (online)", "lobby"),
    0x1DA6D50: ("mo_leave_room", "sceNpMatching2LeaveRoom (online)", "lobby"),
    0x1DA6D60: ("mo_search_room", "sceNpMatching2SearchRoom (online)", "lobby"),
    0x1DA6DB0: ("mo_set_room_external", "sceNpMatching2SetRoomDataExternal (online)", "lobby"),
    0x1DA6DC0: ("mo_set_room_internal", "sceNpMatching2SetRoomDataInternal (online)", "lobby"),
    0x1DA6E10: ("mo_conn_info", "sceNpMatching2SignalingGetConnectionInfoA (online)", "lobby"),
    0x1DA6E20: ("mo_conn_status", "sceNpMatching2SignalingGetConnectionStatus (online)", "lobby"),
    0x1DA5840: ("ma_account_id", "sceNpGetAccountIdA (the online account)", "signin"),
    0x1DA5860: ("ma_online_id", "sceNpGetOnlineId (the online account)", "signin"),
    0x1DA6060: ("sv_save_get", "sceNpTusGetDataA -> the server's save, with a copy on the device", "core"),
    0x1DA6070: ("sv_save_set", "sceNpTusSetDataA -> copy on the device and the server", "core"),
    0x1DA6040: ("sv_save_del", "sceNpTusDeleteMultiSlotDataA -> copy on the device and the server", "core"),
}
NEW_ROUTES = {
    STATUS_STUB: ("fr_status", "sceSystemServiceGetStatus (a lobby chosen on the web page counts as an event)", "lobby"),
    EVENT_STUB: ("fr_event", "sceSystemServiceReceiveEvent (a lobby chosen on the web page: invitation accepted)", "lobby"),
    0x1DA6510: ("fr_dialog_init", "sceInvitationDialogInitialize (message box)", "lobby"),
    0x1DA6520: ("fr_dialog_open", "sceInvitationDialogOpenA (message box with the lobby code)", "lobby"),
    0x1DA6540: ("fr_dialog_status", "sceInvitationDialogUpdateStatus (message box)", "lobby"),
    0x1DA6500: ("fr_dialog_result", "sceInvitationDialogGetResultA (OK)", "lobby"),
    0x1DA6530: ("fr_dialog_term", "sceInvitationDialogTerminate (message box)", "lobby"),
}


def read_account(path):
    """(xuidBase, secret, name) from happydungeons_identity.json or winDurango.json."""
    a = json.load(open(path, encoding="utf-8-sig"))
    base, secret = str(a.get("xuidBase") or ""), str(a.get("secret") or "")
    assert re.fullmatch(r"[1-9][0-9]{0,18}", base) and re.fullmatch(r"[0-9a-fA-F]{16,128}", secret), \
        "%s has no Happy Dungeons account in it" % path
    name = re.sub(r"[^\x20-\x7e]", "", str(a.get("gamertag") or a.get("Gamertag") or "")).strip()[:16]
    return int(base), secret, name


LABEL = "[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"


def read_address(text):
    """(number, port, name): "203.0.113.5:31500" or "play.example.com:31500"; with a name the number is 0.0.0.0 and the game looks it up (find_server_by_name.c).
    page.html readAddress has the same rules."""
    host, _, port = text.partition(":")
    assert re.fullmatch("[0-9]*", port), "%s is no server address" % text
    port = int(port or 31500)
    name = host.lower()
    if re.fullmatch(r"(%s\.)+[a-z]([a-z0-9-]*[a-z0-9])?|localhost" % LABEL, name) and len(name.split(".")[-1]) < 64:
        assert 0 < port < 65536 and len(name) < HOST_SIZE, "%s is no server address" % text
        return ipaddress.IPv4Address(0), port, name
    ip = ipaddress.IPv4Address(host)
    assert 0 < port < 65536 and ip.packed[0] and not (ip.is_multicast or ip.is_unspecified or ip.is_reserved), "%s is no server address" % text
    return ip, port, ""


def config(address, account):
    ip, port, host = address
    base, secret, name = account
    key = hashlib.sha256(b"HDPS4 online key v1\0" + ("%d.%s" % (base, secret)).encode()).digest()
    # mo_online_id copies 16 bytes and the game wants a 0 at the end of an online ID
    code = struct.pack("<II4sHHQ32s16s8x80s", MAGIC, ONLINE_VERSION, ip.packed, port >> 8 | (port & 255) << 8, 0, base, key,
                       (name or "Player").encode()[:15], host.encode())
    assert len(code) == CONFIG_SIZE
    return code


def login_config():
    """the line for shadPS4: the player is its login, the server the one of its settings"""
    return struct.pack("<II", MAGIC, ONLINE_VERSION).ljust(CONFIG_SIZE, b"\0")


class Online:
    """Builds in two steps, because offline_matching_server.c links to online_account.c and online_lobby_client.c to offline_matching_server.c."""

    def __init__(self, build_c, here, tag, state, text):
        self.build_c, self.here, self.tag, self.text = build_c, here, tag + "_online", text
        got = {n: s + 6 + struct.unpack_from("<i", text, s + 2)[0] for n, s in REAL.items()}
        self.links = dict(IMPORTS, hd_state=state, mo_config=CONFIG, mo_solo=SOLO, **got, **LOGIN_JUMPS, **KEPT_JUMPS)
        self.sym, self.code = {}, []

    def c(self, name, base, end, prefix, flags=()):
        ld = " ".join("%s = %#x;" % kv for kv in {**self.links, **self.sym}.items() if not (kv[0].startswith(prefix) and kv[0] in {**LOGIN_JUMPS, **KEPT_JUMPS}))      # there the jumps would hide the functions themselves
        code, sym = self.build_c(*compiled_parts.files(name, self.tag), base, prefix, ld, flags)
        assert base + len(code) <= end, "%s.c is %d bytes too big" % (name, base + len(code) - end)
        self.sym.update(sym)
        self.code.append((base, code, name))
        return (base + len(code) + 15) & ~15

    def account(self, us, saves):
        self.sym.update(us)
        self.sym.update({"save_" + k: saves[k] for k in ("get", "set", "del")})
        self.next = self.c("online_account", CONFIG + CONFIG_SIZE, CAVE_B_END, "ma_")

    def rest(self, m2, jw, dl, prefix):
        self.sym.update(m2)
        self.sym.update(jw)
        self.sym.update(dl)
        self.next = self.c("find_server_by_name", self.next, CAVE_B_END, "fs_")
        self.c("online_lobby_client", CAVE_A, CAVE_A_END, "mo_", ("-Oz",))
        self.next = self.c("sign_in_with_shadps4", self.next, CAVE_B_END, "sp_")
        self.next = self.c("join_a_friend", self.next, CAVE_B_END, "fr_")
        self.next = self.c("jewels_kept_by_server", self.next, min(LOGIN_JUMPS.values()), "mj_", ('-DHD_PREFIX="%s"' % prefix,))
        at = self.c("saves_kept_by_server", CAVE_C + 32, CAVE_C_END, "sv_")
        self.c("events_from_server", at, CAVE_C_END, "ev_", ('-DHD_PREFIX="%s"' % prefix,))

    def lines(self, line, site, config_bytes):
        assert self.text[CONFIG:CONFIG + 4] != struct.pack("<I", MAGIC)
        assert self.text[SOLO:SOLO + 4] != SOLO_ON
        for base, code, name in self.code:
            line("core", base, code, "online play: parts/%s.c (code cave)" % name)
        jump = lambda name, to: b"\xE9" + struct.pack("<i", self.sym[to] - ({**JEWEL_JUMPS, **LOGIN_JUMPS, **KEPT_JUMPS}[name] + 5)) + b"\xCC" * 3  # noqa: E731
        line("core", LOGIN_JUMPS["sp_who"], jump("sp_who", "sp_who") + jump("sp_key", "sp_key"), "online play: jumps to sign_in_with_shadps4.c")
        line("core", CAVE_B_END - 16, jump("jw_fetch", "mj_fetch") + jump("jw_parse", "mj_parse"),
             "online play: jumps to jewels_kept_by_server.c, Happy Jewels kept by the server")
        line("core", CAVE_C, b"".join(jump(n, n) for n in KEPT_JUMPS), "online play: jumps to saves_kept_by_server.c and events_from_server.c")
        site("lobby", SESSION_DATA, bytes.fromhex("554889E54157"),
             b"\xE9" + struct.pack("<i", self.sym["fr_session_data"] - (SESSION_DATA + 5)) + b"\x90",
             "PSN session data of an accepted invitation: the lobby chosen on the web page")
        site("lobby", LOBBY_OPEN, bytes.fromhex("31C041803E000F9FC0"), bytes.fromhex("B8010000000F1F4000"),
             "a lobby can be found as soon as it is open: its PSN session has no name here, and the game hid such a lobby from every search")
        same_on_every_cpu.lines(line, site, self.text)
        line("online", CONFIG, config_bytes, "online server address and player" if config_bytes[16:24] != bytes(8) else "the player is the login of shadPS4")
        line("solo", SOLO, SOLO_ON, "offline lobby while the server cannot be reached")
