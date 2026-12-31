"""Builds the offline and the online patch for Happy Dungeons (CUSA09120, version 01.15), without the patch maker page. Needs Python 3.9 or newer and your own eboot.bin of 01.15, not encrypted; nothing else.

  python build_patches.py <eboot.bin>                                               offline, shadPS4
  python build_patches.py <eboot.bin> --online                                      online, shadPS4 (login and server: in the settings of shadPS4)
  python build_patches.py <eboot.bin> --ps4                                         offline, PS4 with GoldHEN
  python build_patches.py <eboot.bin> --ps4 --online=<address:port> --account=<account file>      online, PS4. The file then holds the key of your account: do not share it

  --out=<folder>      where the patch goes; without it: the folder "made" here
  --offline-lobby     online only: open a lobby on your own console when the server cannot be reached
  --compile=<folder>  compile the C parts anew, after a change in parts/ (compiled_parts.py)

The other patches (frame rate, picture size, lighter graphics, game fixes) lie ready-made in ../shadps4. A PS4 file gets the game fixes too.
In the program: core, signin, lobby, jewels, online are the parts of the patch; players see them as one (one_entry_per_patch.py). "Page A" is the game's own title page, which 01.15 closed; "page B" the one that is used instead."""
import collections
import hashlib
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "dependencies", "HappyDungeons-PS4")]
import compiled_parts  # noqa: E402
import frame_code_builder as fp  # noqa: E402
import local_save_builder_v111 as ls  # noqa: E402
import one_entry_per_patch as one  # noqa: E402
import online_edition as online  # noqa: E402
from compiled_parts import build_c, files, part  # noqa: E402
from frame_code_builder import Asm  # noqa: E402
try:                    # only to check the game's code around the patched places once more
    import capstone
except ImportError:
    capstone = None


def no_branch_into(text, at, size):
    if capstone:
        fp.check_no_branch_into(capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64), text, at, size)


SHA256 = "88d751c7cb6bc737afffb4e661f9c14534c49ee7765a478ff493a4cf92b7967b"
TEXT_SIZE = 0x27B51A0           # code ends here; the rest of its last 16 KiB page (to 0x27b8000) is free
CAVE_SAVE = 0x27B5200
CAVE_NP = 0x27B5A00
BASE = 0x400000                 # patch address = va + BASE
STATE = 0x5D3FE00               # 0x70 bytes of writable memory: unused tail of the data segment's last page
                                # (data ends at 0x5d3fd83; the page runs to 0x5d40000). Zero at start.
                                # +0x30 to +0x5f is a block of the title page that its code reaches through a pointer: never use it
GET_INITIAL_USER = 0x1DA5A40    # sceUserServiceGetInitialUser stub

ONLINE_ID = b"Player"
ACCOUNT_ID = 0x4844000000000001  # fixed; also part of the save file names
BIRTH = (1990, 1, 1)
COUNTRY = b"us"
LANGUAGE = b"en"
AGE = 30

# kernel file calls for the save code
ls.OPEN, ls.READ, ls.WRITE, ls.CLOSE = 0x1DA6BE0, 0x1DA6BF0, 0x1DA6C00, 0x1DA6BC0
ls.CAVE = CAVE_SAVE

M2_CAVE, M2_CAVE_END = 0x8F6280, 0x8F8C80   # offline lobby (offline_matching_server.c, compiled): in functions that nothing reaches

# Master data (AriesDataOrbis/dungeon/json/*.bres: dungeon_game, campaign, puppet, item shop tables ...). v1.11's
# title page A loaded it (its update 0x1a22860 calls 0x247b90 = request, then waits for 0x247c00 = loaded). v1.15 cut
# page A's flow, and page B (which part 1 uses) never loads it. Without it:
#  - a new save gets no gear: page B's save step (0x19dd0ad -> 0x4ea470 -> 0x7876c0 -> 0x771fe0) builds the profiles
#    from dungeon_game.json "playerInitialProfile" (list 0x3dac338, read by 0x1a2ec0), which is empty;
#  - the tutorial hangs at 98%: the dungeon table (0x3dacdc8, dungeon_campaign_param.json) is empty, 0x1a5cc0 finds
#    no dungeon 0, 0x24ab90 starts nothing and the loading controller 0x1a26db0 waits in state 0x204 forever.
# Load request = 0x24a5c0 (loader object 0x5915bf0 +0x28 = 1; also registers the dungeon manager 0x3dd5ab0 with the
# actor system), loaded = 0x24a630 (loader +0x31). md_cave below does both, in page A's
# own order.
CAVE_MD = 0x27B7A00             # up to the select() cave at CAVE_MD + 0x180
MD_REQUEST, MD_LOADED = 0x24A5C0, 0x24A630
MD_ASKED = STATE + 0x28         # byte: load requested
MD_DONE = STATE + 0x29          # byte: delivery and master data done for this title visit
BOOT_STAGE = STATE + 0x2A       # byte: 0 start the delivery, 1 wait for it, 2 wait for the master data
DELIVERY_JOB = 0x5760250        # g_TitleDeliveryJob (made on first use: guard 0x28f4df4, storage 0x575ff70)
DELIVERY_GUARD, DELIVERY_BUF, DELIVERY_VT = 0x28F4DF4, 0x575FF70, 0x28029A0   # vptr as the game stores it (0x2802990 + 0x10)
DELIVERY_CTOR, MEMSET = 0x9971E0, 0x1DA4F00
DELIVERY_START, DELIVERY_BUSY = 0x998F30, 0x998F10          # start(job, user) -> ok; busy(job): state > 1
INDICATOR_SHOW, INDICATOR_HIDE = 0x189BA50, 0x189BAD0       # page B's own (id = page +0x10; 4 = connecting)
PAGEB_STATE3 = 0x19DB857        # page B update, state 3 (save load) entry: add r15,8; mov r13,rbx
PAGEB_EXIT = 0x19DE8BC          # page B update's common exit (stays in the same state)


def md_cave():
    """Run 113. Happy Dungeons' own title (scene dungeon_title, page A: v1.14 0x1a32bc0) does, after sign-in and
    before the save load: state 0xe = the title delivery (start, wait while busy, check the data), then state 0x10 =
    request the master data and wait until it is loaded (also after a failed delivery). The master data loaders read
    the delivered tables (shop catalogs, Happy Cards, rewards, event) by name once, so this order matters. v1.15 cut
    page A; the patch boots the generic title (scene title, page B), which loads the save first (state 3), delivers
    later (state 7) and never loads the master data. This cave makes page B do page A's two steps at the start of its
    state 3, once per boot, waiting the way page B's own states wait (its update returns and runs state 3 again next
    frame). Page B's own delivery in state 7 runs again later, as it does on every return to the title.

    On every title visit, not once per boot. Page A ran states 0xe and 0x10 on each visit (v1.14
    0x1a32bc0), and its setup stopped the dungeon manager (DUNGEON_MGR_STOP, see pagea_setup_cave), which the master
    data request 0x24a5c0 (TitleFlow) starts again. Done once per boot, the manager stayed stopped from the second
    title visit on (recorded live), and menu characters that need it lost parts (the Insanity Shop
    character's face). pagea_setup_cave clears the three flags at each page setup."""
    a = Asm(CAVE_MD)
    a.label("state3")                                # r14 = page; rbx, r15 live (callee-saved); rsp 16-aligned
    a.rel("C605", LOGIN_STAGE, b"\x00")             # a new title run: no login pending (login_cave)
    a.rel("803D", MD_DONE, b"\x00"); a.jcc("85", "go")
    a.rel("0FB605", BOOT_STAGE)                      # movzx eax,byte [stage]
    a.raw("3C01"); a.jcc("84", "wait_del")
    a.raw("3C02"); a.jcc("84", "md")
    # stage 0: make the delivery job as the game does on first use, then start it for this page's user
    a.rel("803D", DELIVERY_GUARD, b"\x00"); a.jcc("84", "have_job")
    a.rel("C605", DELIVERY_GUARD, b"\x00")
    a.rel("488D3D", DELIVERY_BUF); a.raw("31F6 BAD0020000"); a.call(MEMSET)
    a.rel("488D3D", DELIVERY_BUF); a.call(DELIVERY_CTOR)
    a.rel("488D05", DELIVERY_VT); a.rel("488D3D", DELIVERY_BUF)
    a.raw("488907"); a.rel("48893D", DELIVERY_JOB)   # mov [rdi],rax; mov [job],rdi
    a.label("have_job")
    a.rel("488B3D", DELIVERY_JOB); a.raw("418B7618"); a.call(DELIVERY_START)   # start(job, [page+0x18])
    a.raw("84C0"); a.jcc("84", "to_md")              # could not start: on to the master data, as page A does
    a.raw("418B7E10 BE04000000"); a.call(INDICATOR_SHOW)
    a.rel("C605", BOOT_STAGE, b"\x01"); a.jmp("exit")
    a.label("wait_del")
    a.rel("488B3D", DELIVERY_JOB); a.call(DELIVERY_BUSY)
    a.raw("84C0"); a.jcc("85", "exit")
    a.raw("418B7E10"); a.call(INDICATOR_HIDE)
    a.label("to_md")
    a.rel("C605", BOOT_STAGE, b"\x02")
    a.label("md")
    a.rel("803D", MD_ASKED, b"\x00"); a.jcc("85", "asked")
    a.rel("C605", MD_ASKED, b"\x01"); a.call(MD_REQUEST)
    a.label("asked")
    a.call(MD_LOADED); a.raw("84C0"); a.jcc("84", "exit")
    a.rel("C605", MD_DONE, b"\x01")
    a.label("go")
    a.raw("4983C708 4989DD"); a.jmp(PAGEB_STATE3 + 7)   # the replaced add r15,8; mov r13,rbx
    a.label("exit")
    a.jmp(PAGEB_EXIT)
    return a.link(), CAVE_MD + a.labels["state3"]


# Daily login. Happy Dungeons' own title (v1.14 page A 0x1a32bc0) runs the login in state 0x12, after the
# Happy Jewels check (0xf) and the item conversion (0x13, 0x14; v1.15 does that on the top menu), before the save
# write (0x15). The login (object *0x59a4258, ticked every frame by 0xd9e8a0 from the frame loop; steps 0xd9f080,
# 0xd9f990, 0xda1260, 0xda1990, all local) compares the clock with the save's last login and grants the daily login
# bonus (tables LoginBonus, CampaignLoginBonus, LoginBonusReward in the master data; items to the gift inbox).
# Page B (v1.15) has the Happy Jewels check and the save write in its state 9 but never logs in; in v1.15 only the
# page for a player joining a game (0x1a9cc40) calls Login_Start.
LOGIN_CAVE = 0xE2FF00           # free room after delivered_data_from_files.c in the unreachable body of 0xe2f880 (up to the pictures cave)
LOGIN_STAGE = STATE + 0x2C      # byte: 0 none, 1 login running, 2 its failure message is up (reset by state 3)
LOGIN_SAVE = STATE + 0x2D       # byte: the Happy Jewels check's "save needed", kept while the login runs
LOGIN_START, LOGIN_IS_DONE, LOGIN_SUCCEEDED = 0xD9EBB0, 0xD9ECE0, 0xD9EDC0
PAGEB_RESUME = 0x130            # page B's place: 0..0xc enter that state from its top (jump table 0x19db201), more resumes inside one
PAGEB_STATE9 = 0x19DBDB6        # page B update, state 9 entry: mov edi,[r14+0x10]; mov esi,4 (then show "connecting")
PAGEB_JEWELS_DONE = 0x19DBDFD   # state 9 after the Happy Jewels check: mov r15b,al (save needed); jmp 0x19dc1c3
PAGEB_SAVE_STEP = 0x19DC1C3     # state 9's save write (if r15b), then on to state 0xb
PAGEB_DIALOG = 0x19DEA80        # page B's message (owner page +0xf0, key, kind, -1, on close, 0, 0, two buffers)
PAGEB_TO_TITLE = 0x19DEB50      # page B's "back to the title" on close (twin of page A's 0x1a38650)
CHILD_FIND, DIALOG_TYPE = 0x3E680, 0x289FFA8   # find child (list page +0xf8, id 0x69 = the message); its type tag slot
PAGEB_MSG_TYPE_CMP = 0x19DC1A1  # page B own message check: cmp rax,[rip+...] naming DIALOG_TYPE (main asserts it)


def login_cave():
    """Page A's state 0x12 in page B's state 9, between the Happy Jewels check and the save write: Login_Start(user),
    show "connecting"; each frame until the login is done (while a message the login shows is up, hide the
    indicator, as page A does); then hide it, OR the login's success into "save needed" (a granted bonus is saved by
    the save write that follows) and, if the login failed, show page A's message Dialog_Error_Login_Failure ("An error
    occurred while logging in. You will be returned to the Title Screen.") with page B's back-to-title close, and wait
    while it is up. Page B returns and runs state 9 again next frame; the entry hook sends a running login here
    instead of starting the Happy Jewels check again. The message call and its buffers are page B's own (its
    marketplace error in this state, 0x19dc0c7).

    Page B keeps its place in [page+0x130] (PAGEB_RESUME): a state number (0..0xc) enters that state from its top,
    a larger value resumes inside one. When the Happy Jewels check is not done on its first frame, state 9 stores
    0x323, and each later frame resumes at 0x19dbdd1 (is the check done), which falls into the start hook without
    passing the entry. So the start sets [page+0x130] = 9: without it the start ran every frame and
    Login_Start restarted the finished login, so the title never went on."""
    a = Asm(LOGIN_CAVE)
    a.label("entry")                                 # state 9 entry; r14 = page, r13 set before the switch
    a.rel("803D", LOGIN_STAGE, b"\x00"); a.jcc("85", "resume")
    a.raw("418B7E10 BE04000000"); a.jmp(PAGEB_STATE9 + 9)   # the replaced mov edi,[r14+0x10]; mov esi,4
    a.label("start")                                 # al = the Happy Jewels check's "save needed"
    a.rel("8805", LOGIN_SAVE)
    a.raw("418B7E18"); a.call(LOGIN_START)           # Login_Start([page+0x18])
    a.raw("418B7E10 BE04000000"); a.call(INDICATOR_SHOW)
    a.rel("C605", LOGIN_STAGE, b"\x01")
    a.raw("41C786" + struct.pack("<I", PAGEB_RESUME).hex() + "09000000")   # mov dword [r14+0x130],9: state 9 from its top
    a.label("resume")
    a.rel("803D", LOGIN_STAGE, b"\x02"); a.jcc("84", "msg_wait")
    a.call(LOGIN_IS_DONE); a.raw("84C0"); a.jcc("85", "done")
    a.call("msg_up"); a.raw("84C0"); a.jcc("84", "exit")
    a.raw("418B7E10"); a.call(INDICATOR_HIDE)
    a.jmp("exit")
    a.label("done")
    a.raw("418B7E10"); a.call(INDICATOR_HIDE)
    a.call(LOGIN_SUCCEEDED); a.rel("0805", LOGIN_SAVE)   # or [save],al
    a.raw("84C0"); a.jcc("85", "go")
    a.raw("488DBDD0FBFEFF 31F6 BA05080000"); a.call(MEMSET)   # lea rdi,[rbp-0x10430]; 0x805 bytes
    a.raw("C685F80AFFFF00 C685380BFFFF00 C685780BFFFF00 C685B80BFFFF00")   # bytes [rbp-0xf508/-0xf4c8/-0xf488/-0xf448]
    a.raw("C785080CFFFF00000000")                    # mov dword [rbp-0xf3f8],0
    a.raw("488DBD5404FFFF 31F6 BA10020000"); a.call(MEMSET)   # [rbp-0xfbac], 0x210 bytes
    a.raw("488DBD6C06FFFF 31F6 BA01040000"); a.call(MEMSET)   # [rbp-0xf994], 0x401 bytes
    a.raw("48B8FFFFFFFF01010101 488985EC0AFFFF")     # mov qword [rbp-0xf514],0x1010101ffffffff
    a.raw("4883EC08 498DBEF0000000"); a.rel("488D35", "key")
    a.raw("BA04000000 B9FFFFFFFF"); a.rel("4C8D05", PAGEB_TO_TITLE); a.raw("4531C9")
    a.raw("488D85D0FBFEFF 50 488D85F80AFFFF 50 6A00"); a.call(PAGEB_DIALOG)
    a.raw("4883C420")
    a.rel("C605", LOGIN_STAGE, b"\x02")
    a.label("msg_wait")
    a.call("msg_up"); a.raw("84C0"); a.jcc("85", "exit")
    a.label("go")
    a.rel("C605", LOGIN_STAGE, b"\x00")
    a.rel("448A3D", LOGIN_SAVE)                      # mov r15b,[save]
    a.jmp(PAGEB_SAVE_STEP)
    a.label("exit")
    a.jmp(PAGEB_EXIT)
    a.label("msg_up")                                # al = page B's message is up (its own check, 0x19dc176)
    a.raw("53 498BBEF8000000 BE69000000"); a.call(CHILD_FIND)
    a.raw("4885C0"); a.jcc("84", "msg_no")
    a.raw("4889C3 488B03 488DBD90EFFFFF 4889DE FF10 488B8590EFFFFF")
    a.rel("483B05", DIALOG_TYPE); a.jcc("85", "msg_no")
    a.raw("807B1D00 0F95C0 5B C3")
    a.label("msg_no")
    a.raw("31C0 5B C3")
    a.label("key")
    a.b += b"Dialog_Error_Login_Failure\0"
    return a.link(), {k: LOGIN_CAVE + a.labels[k] for k in ("entry", "start")}


PAGEB_SETUP_END = 0x19DA7FC    # page B setup (vtable +0x78): mov dword [r14+0x140],5.0 (page A: +0x1b4 = 5.0, then its resets)
MSG_RESET = 0x1879750           # page A: message object 0x69, free its three owned sub-dialogs (0x19796f0)
DLG_REG, DLG_REG_CLEAR = 0x4FC8A80, 0x53B5E0   # menu model registry (g_MenuModelReg, class 0x53a270) and its rrm cache clear
DUNGEON_MGR_STOP = 0x24BF70     # ActorSystem_Register(0x58f9840, dungeon manager, 0, 0, 0): asks the actor system to
                                # stop the manager when it runs; TitleFlow 0x24a5c0
                                # starts it again (ActorSystem_Register(..., 1, 0, 1)) with the master data request
SEEN_FLAGS = 0x4FEE5C0          # two "already shown" bytes (set by 0x190aeb0 and 0x1b09280), page A clears both


def pagea_setup_cave(at):
    """Page A's per-visit setup steps that page B (Happy Wars' title) does not have.

    Page A setup 0x1a29950, at the same point as page B's +0x140 = 5.0 (page A's +0x1b4 = 5.0):
    free the message object's owned sub-dialogs, clear the menu model cache (page A does it as well as the task
    0x188cd00 on the way to the title), stop the dungeon manager, clear the two seen flags. Page A then
    starts the manager again in the same visit with its master data request (state 0x10); so the boot step
    (md_cave) runs again on each visit: its flags are cleared here. Page B already runs page A's other steps (0x189f4e0 in its open, 0xa67e00 in its
    update). Main thread, page setup, before page B makes any dialog: the same moment page A ran them."""
    a = Asm(at)
    a.raw("53 4883EC28")                                    # push rbx; sub rsp,0x28 (rsp stays 16-aligned)
    a.raw("4C89F7 BE69000000"); a.call(CHILD_FIND)          # rax = child 0x69 of page r14
    a.raw("4885C0"); a.jcc("84", "no_msg")
    a.raw("4889C3 488B03 488D3C24 4889DE FF10 488B0424")    # type of it (vfunc 0) into [rsp]
    a.rel("483B05", DIALOG_TYPE); a.jcc("85", "no_msg")
    a.raw("4889DF"); a.call(MSG_RESET)
    a.label("no_msg")
    a.rel("488B3D", DLG_REG)                                # mov rdi,[registry]
    a.raw("4885FF"); a.jcc("84", "no_reg")
    a.call(DLG_REG_CLEAR)
    a.label("no_reg")
    a.call(DUNGEON_MGR_STOP)
    a.rel("C605", MD_ASKED, b"\x00"); a.rel("C605", MD_DONE, b"\x00"); a.rel("C605", BOOT_STAGE, b"\x00")
    a.rel("C605", SEEN_FLAGS, b"\x00"); a.rel("C605", SEEN_FLAGS + 1, b"\x00")
    a.raw("4883C428 5B")
    a.raw("41C786400100000000A040 4C89F7")                  # the replaced mov, and rdi = page again
    a.jmp(PAGEB_SETUP_END + 11)
    return a.link()


compiled_parts.DEFINES = ("-DACCOUNT_ID=%#xULL" % ACCOUNT_ID, '-DONLINE_ID="%s"' % ONLINE_ID.decode())
CHECK_CB_GOT = None             # GOT slot of the sceNpCheckCallback import, read from its stub in main()
M2_SRC, M2_BIN, M2_SYMS = files("offline_matching_server")          # the prebuilt copy is used when clang is not installed
DL_SRC, DL_BIN, DL_SYMS = files("delivered_data_from_files")          # the prebuilt copy is used when clang is not installed

# Delivered data loader (delivered_data_from_files.c): in the body of 0xe2f880 (PSN invitation session create), which patch 10 makes
# return at once. Nothing calls, jumps or points into 0xe2f883..0xe307f0 (checked over the whole eboot); the next
# function starts at 0xe307f0.
CAVE_DL, CAVE_DL_END = 0xE2F890, 0xE30400

# Calls of page A's block left out of the copy. With the whole block, sound and brightness were right but the
# camera was wrong all the time, even after changing the camera options. Test: leave out the per-controller setting
# 0x54d9d0(0x4fda684, save byte +0x24) (at 0x1a2a279; 0x54edd0 writes byte +0x4c of 4 per-controller records, 0x50
# apart, and resets the controller's state 0x54ec70 when it is 0). Page B's own block never made this call.
# Still wrong without it. Also leave out the game/HUD flag 0x108b20(0x394eb90, save byte +0x39) (at
# 0x1a2a311; it writes GameMain +0x4b322 and the global 0x28afcb0, read only by 0x12eb0, a render value).
SETTINGS_SKIP = {0x1A2A279, 0x1A2A311}
CAVE_SET = 0xE30400             # saved settings at load (12. below), up to 0xe307f0, same unreachable body


def settings_cave(text):
    """Page A's "apply the loaded save's settings" block (0x1a2a251-0x1a2a360), copied for page B's apply step.
    Instructions are copied one by one; rel32 calls/jumps and rip-relative operands are re-aimed at the same targets.
    Changes: the user index is read from page +0x18 (page B's field) instead of +0x14 (page A's), and the block's
    skip (`je 0x1a2a360`) and its end continue in page B after its own block (0x19def2f)."""
    if not capstone:                                               # as made with it
        return bytes.fromhex(compiled_parts.ready()["settings_cave"])
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    lo, hi, back = 0x1A2A251, 0x1A2A360, 0x19DEF2F
    out = bytearray()
    for i in md.disasm(bytes(text[lo:hi]), lo):
        b = bytearray(i.bytes)
        here = CAVE_SET + len(out)
        if i.address in SETTINGS_SKIP:
            out += b"\x90" * i.size                                # left out (see SETTINGS_SKIP)
            continue
        if i.address == lo:
            assert bytes(b) == bytes.fromhex("418B7E14"), "page A block changed"
            b = bytearray.fromhex("418B7E18")                      # mov edi,[r14+0x18]
        elif i.bytes[0] in (0xE8, 0xE9):                           # call/jmp rel32
            target = i.address + 5 + struct.unpack_from("<i", i.bytes, 1)[0]
            b[1:5] = struct.pack("<i", target - (here + 5))
        elif i.bytes[:2] == b"\x0f\x84":                         # je rel32 (the skip): to the end
            assert i.address + 6 + struct.unpack_from("<i", i.bytes, 2)[0] == hi
            b = bytearray(b"\x0f\x84") + b"\0\0\0\0"
            skip = len(out)
        elif "rip" in i.op_str:
            disp_at = i.disp_offset
            target = i.address + i.size + i.disp
            b[disp_at:disp_at + 4] = struct.pack("<i", target - (here + i.size))
        else:
            assert not (i.bytes[0] in (0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x7C, 0x7D, 0x7E, 0x7F, 0xEB)), \
                "short jump in the copied block at %#x" % i.address
        out += b
    end = len(out)
    struct.pack_into("<i", out, skip + 2, end - (skip + 6))
    out += b"\xE9" + struct.pack("<i", back - (CAVE_SET + end + 5))
    if compiled_parts.LLVM:
        compiled_parts.keep("settings_cave", out.hex())
    return bytes(out)


# libSceNpMatching2 import stub -> offline_matching_server.c function. The event each reply carries is the one the game's own
# wrapper (0x1652190 ... 0x1652e10) records as expected for that request.
M2_ROUTES = {
    0x1DA58B0: ("m2_create_ctx", "sceNpMatching2CreateContextA (one context for each user)"),
    0x1DA58D0: ("m2_reg_ctx_cb", "sceNpMatching2RegisterContextCallback"),
    0x1DA58A0: ("m2_start", "sceNpMatching2ContextStart (started event follows)"),
    0x1DA58C0: ("m2_destroy_ctx", "sceNpMatching2DestroyContext"),
    0x1DA5C20: ("m2_server_id", "sceNpMatching2GetServerId (server 1)"),
    0x1DA5C50: ("m2_reg_room", "sceNpMatching2RegisterRoomEventCallback"),
    0x1DA5C60: ("m2_reg_sig", "sceNpMatching2RegisterSignalingCallback"),
    0x1DA5C70: ("m2_default_opt", "sceNpMatching2SetDefaultRequestOptParam"),
    0x1DA6C60: ("m2_create_join_room", "sceNpMatching2CreateJoinRoomA (we own a new room)"),
    0x1DA6C70: ("m2_lobby_info_list", "sceNpMatching2GetLobbyInfoList"),
    0x1DA6C80: ("m2_lobby_member", "sceNpMatching2GetLobbyMemberDataInternal"),
    0x1DA6C90: ("m2_lobby_member_list", "sceNpMatching2GetLobbyMemberDataInternalList"),
    0x1DA6CA0: ("m2_room_ext_list", "sceNpMatching2GetRoomDataExternalList (our room)"),
    0x1DA6CB0: ("m2_get_room_internal", "sceNpMatching2GetRoomDataInternal"),
    0x1DA6CC0: ("m2_member_ext_list", "sceNpMatching2GetRoomMemberDataExternalList (none)"),
    0x1DA6CD0: ("m2_get_member_internal", "sceNpMatching2GetRoomMemberDataInternal"),
    0x1DA6CE0: ("m2_user_info_list", "sceNpMatching2GetUserInfoListA (none)"),
    0x1DA6CF0: ("m2_world_list", "sceNpMatching2GetWorldInfoList (worlds 1-10)"),
    0x1DA6D00: ("m2_grant_owner", "sceNpMatching2GrantRoomOwner"),
    0x1DA6D10: ("m2_join_lobby", "sceNpMatching2JoinLobby"),
    0x1DA6D20: ("m2_join_room", "sceNpMatching2JoinRoomA (further players of this console)"),
    0x1DA6D30: ("m2_kickout", "sceNpMatching2KickoutRoomMember"),
    0x1DA6D40: ("m2_leave_lobby", "sceNpMatching2LeaveLobby"),
    0x1DA6D50: ("m2_leave_room", "sceNpMatching2LeaveRoom"),
    0x1DA6D60: ("m2_search_room", "sceNpMatching2SearchRoom (no rooms)"),
    0x1DA6D70: ("m2_lobby_chat", "sceNpMatching2SendLobbyChatMessage"),
    0x1DA6D80: ("m2_room_chat", "sceNpMatching2SendRoomChatMessage"),
    0x1DA6D90: ("m2_room_message", "sceNpMatching2SendRoomMessage"),
    0x1DA6DA0: ("m2_set_lobby_member", "sceNpMatching2SetLobbyMemberDataInternal"),
    0x1DA6DB0: ("m2_set_room_external", "sceNpMatching2SetRoomDataExternal"),
    0x1DA6DC0: ("m2_set_room_internal", "sceNpMatching2SetRoomDataInternal"),
    0x1DA6DD0: ("m2_set_member_internal", "sceNpMatching2SetRoomMemberDataInternal"),
    0x1DA6DE0: ("m2_set_signaling_opt", "sceNpMatching2SetSignalingOptParam"),
    0x1DA6DF0: ("m2_set_user_info", "sceNpMatching2SetUserInfo"),
    0x1DA6E10: ("m2_conn_info", "sceNpMatching2SignalingGetConnectionInfoA (no peers)"),
    0x1DA6E20: ("m2_conn_status", "sceNpMatching2SignalingGetConnectionStatus (no peers)"),
    0x1DA5B60: ("m2_local_net_info", "sceNpMatching2SignalingGetLocalNetInfo (127.0.0.1, NAT type 2)"),
    0x1DA5B10: ("m2_nat_info", "sceNetCtlGetNatInfo (STUN test done, NAT type 2)"),
}

# Which part of the patch each routed stub belongs to (the rest of the PSN routes are "signin").
CORE_STUBS = {0x1DA57D0, 0x1DA5950, 0x1DA6030, 0x1DA6050, 0x1DA6020, 0x1DA5960, 0x1DA6060, 0x1DA6070, 0x1DA6040}


def build_m2(us_me, edition=""):
    """Compiles offline_matching_server.c for M2_CAVE. Returns (code, {function: va}). It links to console_users_signed_in.c's us_me, which
    differs between the PC and PS4 builds, so each build keeps its own prebuilt copy (as users and dlocal do)."""
    tag = ("_ps4" if ls.PREFIX.startswith(b"/data") else "") + edition
    return build_c(M2_SRC, M2_BIN.replace(".bin", tag + ".bin"), M2_SYMS.replace(".json", tag + ".json"), M2_CAVE, "m2_",
                   "hd_state = %#x; hd_malloc = 0x1DA5D90; hd_free = 0x1DA4F30; us_me = %#x;"
                   % (STATE, us_me))


US_SRC = part("console_users_signed_in", ".c")


def build_users(base):
    """Compiles console_users_signed_in.c (each console user signed in as themselves) for `base`, after the save cave."""
    tag = "_ps4" if ls.PREFIX.startswith(b"/data") else ""
    return build_c(US_SRC, part("console_users_signed_in", tag + ".bin"), part("console_users_signed_in", tag + ".json"),
                   base, "us_",
                   "hd_state = %#x; k_open = 0x1DA6BE0; k_read = 0x1DA6BF0; k_write = 0x1DA6C00; k_close = 0x1DA6BC0; "
                   "u_name = 0x1DA5A70; u_list = 0x1DA5A50; u_initial = %#x;" % (STATE, GET_INITIAL_USER),
                   ('-DHD_PREFIX="%s"' % ls.PREFIX.decode(),))


def build_dl():
    """Compiles delivered_data_from_files.c for CAVE_DL. Returns (code, {function: va})."""
    ps4 = ls.PREFIX.startswith(b"/data")
    return build_c(DL_SRC, DL_BIN.replace(".bin", "_ps4.bin") if ps4 else DL_BIN,
                   DL_SYMS.replace(".json", "_ps4.json") if ps4 else DL_SYMS, CAVE_DL, "dl_",
                   "hd_delivery = 0x5071F18; hd_malloc = 0x1DA5D90; hd_free = 0x1DA4F30; k_open = 0x1DA6BE0; "
                   "k_read = 0x1DA6BF0; k_lseek = 0x1DA6BD0; k_close = 0x1DA6BC0;",
                   ('-DHD_SERVERDATA="/data/serverdata/"',) if ps4 else ())


JW_SRC = part("happy_jewels", ".c")
JW_CAVE, JW_CAVE_END = 0xD64360, 0xD64620   # body of 0xd64350 after patch 14's stub, up to PUSH_CAVE; next function at 0xd646d0


def build_jw():
    """Compiles happy_jewels.c for JW_CAVE (the save prefix differs between the PC and PS4 builds)."""
    tag = "_ps4" if ls.PREFIX.startswith(b"/data") else ""
    return build_c(JW_SRC, part("happy_jewels", tag + ".bin"), part("happy_jewels", tag + ".json"),
                   JW_CAVE, "jw_", ("hd_state = %#x; " % STATE) + "k_open = 0x1DA6BE0; k_read = 0x1DA6BF0; k_write = 0x1DA6C00; k_close = 0x1DA6BC0;",
                   ('-DHD_PREFIX="%s"' % ls.PREFIX.decode(), "-DJEWELS=%du" % JEWELS))


NT_CAVE, NT_CAVE_END = 0x1A29660, 0x1A2AA70   # dead title page A


def np_caves(poll, us):
    """Replacement functions for the import stubs. Returns (code, {stub va: entry va}, notes)."""
    a = Asm(CAVE_NP)
    routes = []                      # (stub va, label, name)

    def fn(label, hexcode, *stubs):
        a.align(16, b"\xCC")
        a.label(label)
        a.raw(hexcode)
        for stub, name in stubs:
            routes.append((stub, label, name))

    ret0 = "31C0 C3"                 # xor eax,eax; ret
    fn("get_state", "C706 02000000" + ret0,                                    # *state = 2 (signed in)
       (0x1DA5880, "sceNpGetState"))
    fn("has_signed_up", "C606 01" + ret0,                                      # *hasSignedUp = true
       (0x1DA5890, "sceNpHasSignedUp"))
    # sceNpGetOnlineId / sceNpGetAccountIdA: per user, in console_users_signed_in.c (routed below, after the stub table)
    y, m, d = BIRTH
    fn("birth", "C706" + struct.pack("<HBB", y, m, d).hex() + ret0,           # {u16 year; u8 month; u8 day}
       (0x1DA5830, "sceNpGetAccountDateOfBirthA"))
    fn("country", "C706" + COUNTRY.ljust(4, b"\0").hex() + ret0,              # {char data[2]; term; pad}
       (0x1DA5820, "sceNpGetAccountCountryA"))
    fn("language", "48C702" + LANGUAGE.ljust(4, b"\0").hex() + "48C74208 00000000" + ret0,   # 16-byte code
       (0x1DA5850, "sceNpGetAccountLanguageA"))
    fn("parental", "C602" + bytes([AGE]).hex() + "66C701 0000 C64102 00" + ret0,   # *age; info = no restrictions
       (0x1DA5870, "sceNpGetParentalControlInfoA"))
    fn("poll", "C706 00000000" + ret0,                                         # finished, result 0 (success)
       (0x1DA58F0, "sceNpPollAsync"))
    fn("np_request", "B8 01100000 C3", (0x1DA5800, "sceNpCreateAsyncRequest"))
    fn("tus_ctx", "B8 01200000 C3", (0x1DA5950, "sceNpTusCreateNpTitleCtxA"))
    fn("tus_request", "B8 01300000 C3", (0x1DA6030, "sceNpTusCreateRequest"))
    fn("webapi_ctx", "B8 01400000 C3", (0x1DA59A0, "sceNpWebApiCreateContextA"))
    # State and reachability callbacks: remember them, then deliver "reachable" and "signed in" once for the
    # initial user on the first sceNpCheckCallback, as PSN does after sign-in. The game's handlers (0x51c7a0,
    # 0x51c9d0) fill its per-user PSN record (+0x9c reachability, +0x98 state, online ID) and notify listeners.
    def store(off_cb, off_ud):
        a.rel("48893D", STATE + off_cb)              # mov [cb],rdi
        a.rel("488935", STATE + off_ud)              # mov [userdata],rsi

    a.align(16, b"\xCC"); a.label("reg_state")
    store(0, 8); a.raw("B801000000 C3")              # callback id 1
    routes.append((0x1DA5910, "reg_state", "sceNpRegisterStateCallbackA (remember callback)"))
    a.align(16, b"\xCC"); a.label("reg_reach")
    store(0x10, 0x18); a.raw(ret0)
    routes.append((0x1DA5900, "reg_reach", "sceNpRegisterNpReachabilityStateCallback (remember callback)"))

    # sceNpCheckCallback: deliver the offline lobby's replies (m2_poll), then "signed in" once, then run the real
    # sceNpCheckCallback through the import's GOT slot, so real PSN / shadNet callbacks still arrive when the
    # sign-in or lobby part of the patch is switched off.
    a.align(16, b"\xCC"); a.label("check_cb")
    a.raw("53 4883EC10")                             # push rbx; sub rsp,0x10
    a.call(poll)
    a.call(us["us_check"])                           # "reachable" + "signed in" to each newly logged-in user
    a.raw("4883C410 5B")                             # add rsp,0x10; pop rbx
    a.rel("FF25", CHECK_CB_GOT)                      # jmp [GOT]: the real sceNpCheckCallback
    routes.append((0x1DA57D0, "check_cb", "sceNpCheckCallback (lobby replies, sign-in per user, then the real one)"))

    fn("ok", ret0,
       (0x1DA57E0, "sceNpCheckNpAvailabilityA"), (0x1DA57F0, "sceNpCheckNpReachability"),
       (0x1DA5930, "libSceNpManager C0gNCiRIi4U (async check, case 4)"),
       (0x1DA57C0, "sceNpAbortRequest"), (0x1DA5810, "sceNpDeleteRequest"),
       (0x1DA5990, "sceNpUnregisterStateCallbackA"),
       (0x1DA5970, "libSceNpManager cRILAEvn+9M (unregister reachability callback)"),
       (0x1DA5980, "libSceNpManager xViqJdDgKl0 (unregister Plus callback)"),
       (0x1DA58E0, "sceNpNotifyPlusFeature"),
       (0x1DA6050, "sceNpTusDeleteRequest"), (0x1DA6020, "libSceNpTus 2eq1bMwgZYo (abort request)"),
       (0x1DA5960, "libSceNpTus H3uq7x0sZOI (delete title context)"),
       (0x1DA59B0, "libSceNpWebApi XUjdsSTTZ3U (delete context)"))
    code = a.link()
    entry = {stub: CAVE_NP + a.labels[label] for stub, label, _ in routes}
    names = {stub: name for stub, _, name in routes}
    entry[0x1DA5860] = us["us_online_id"]; names[0x1DA5860] = "sceNpGetOnlineId (the user's console name, console_users_signed_in.c)"
    entry[0x1DA5840] = us["us_account_id"]; names[0x1DA5840] = "sceNpGetAccountIdA (one account per user, console_users_signed_in.c)"
    return code, entry, names


JEWELS = 0   # Happy Jewels a new player starts with, as in the game itself (use_limit; use_count 0)
PARTS = (
    ("core", "Offline 1/3: title screen, saves and settings (v1.15)",
     "Always needed. Skips the end-of-service screen, keeps your saves on your device, and applies the volume and "
     "brightness from your save."),
    ("signin", "Offline 2/3: sign-in without PSN (v1.15)",
     "Signs every console user in as themselves, guests too, each with saves of their own. Turn off only when "
     "shadPS4 signs you in through its shadNet."),
    ("lobby", "Offline 3/3: offline lobby, solo (v1.15)",
     "Opens quest lobbies without a server. You always host your own lobby and nobody can join over the "
     "network. Turn off only when you use a matching server through shadPS4's shadNet."),
    ("jewels", "Enable Happy Jewels without the PlayStation Store",
     "Keeps the number of your Happy Jewels in a file next to your local saves (hds_jewels_ and the account number)."),
    ("shadfix", "shadPS4: Disable light-based emulator crashes",
     "Disables some lights that cause shadPS4 to crash. This patch will be removed once the fix in the emulator is applied."),
    ("shadmovie", "shadPS4: Fix movie play speed",
     "Fixes movies playing too fast above 30 fps."),
)


def main():
    global CHECK_CB_GOT
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    d = open(args[0], "rb").read()
    if hashlib.sha256(d).hexdigest() != SHA256:
        sys.exit("not the v01.15 eboot.bin this patch was made for (sha256 differs)")
    text = d[0x4000:0x4000 + TEXT_SIZE]
    ps4 = "--ps4" in sys.argv
    if ps4:   # real PS4: v1.15's param.sfo has DOWNLOAD_DATA_SIZE 0, so there is no /download0
        ls.PREFIX = b"/data/hds_"
    taken = []                                   # (from, to, part): two writes to one place hide each other

    told = {}
    option = {k: v for k, _, v in (x[2:].partition("=") for x in sys.argv if x.startswith("--"))}
    compiled_parts.LLVM = option.get("compile", "")
    if option.get("online") == "":
        option["online"] = online.LOGIN
    by_login = option.get("online") == online.LOGIN      # shadPS4: its own login and server settings, nothing about them in the patch
    if "online" in option and not by_login and "account" not in option or by_login and ps4 or not ps4 and "account" in option:
        sys.exit("PS4: --online=<address:port> and --account=<account file> go together. shadPS4: --online alone, the login and the server stand in its settings.")
    on_config = online.login_config() if by_login else "online" in option and online.config(online.read_address(option["online"]), online.read_account(option["account"]))
    parts = online.named(PARTS, by_login) if on_config else PARTS
    lines = {key: [] for key, _, _ in parts}

    def line(part, va, value, comment):
        for a, b, other in taken:
            if va < b and a < va + len(value):
                sys.exit("%#x-%#x (%s) %r is written twice: %#x-%#x (%s) %r is there already." % (va, va + len(value), part, comment[:70], a, b, other, told[a]))
        taken.append((va, va + len(value), part))
        told[va] = comment[:70]
        lines[part].append("            <!-- %s -->" % comment)
        lines[part].append('            <Line Type="bytes" Address="0x%08X" Value="%s"/>' % (va + BASE, value.hex().upper()))

    def site(part, va, old, new, comment):
        assert text[va:va + len(old)] == old, "unexpected bytes at %#x" % va
        line(part, va, new, comment)

    # 1. title page B
    site("core", 0x18B9DF6, bytes.fromhex("E8D5070000"), b"\xE8" + struct.pack("<i", 0x188F1F0 - (0x18B9DF6 + 5)),
         "title: create title page B (0x188f1f0) instead of the service-end page A (0x18ba5d0)")
    # Title music. Page B's setup step (vtable +0x78, 0x19da0f0) starts BGM number 10 when no music is
    # playing (else it switches to MENU_BGM_Title through 0xa5c930). In the stock flow page A came first and had
    # started BGM 40020 (0x9c54, its step +0x80 at 0x1a29f9d), so page B only switched. Shown first, page B started
    # 10 (Happy Wars' title track, apparently not in Happy Dungeons' banks): silent title. Start 40020 as page A did.
    site("core", 0x19DA3FF, bytes.fromhex("BE0A000000"), bytes.fromhex("BE549C0000"),
         "title music: page B starts BGM 40020 (page A's title track) instead of 10")
    # 1b. Title object. Page B looks up Happy
    #     Wars' title object 0x6d and sets its flag 0x10 when the title opens (0x19dc483) and clears it when it
    #     closes (0x19de948). 0x6d is not in Happy Dungeons' title layout, so the setter got null and crashed. The
    #     layout has Happy Dungeons' own title object 0x45e there (type 0x289faa8), and page A sets flag 0x8010 on
    #     it at the same two points (v1.14 0x1a32bc0 state 5 and its close) through HdTitleObj_SetFlag 0x18dea10.
    #     Its bits switch on watchers in its update 0x18dcf80: 0x10 the lost-controller warning 0x18ddec0 (a signed-in
    #     user whose controller is gone for 1 s gets Connection to X's controller was lost), 0x8000 the invitation
    #     handler 0x18dccb0. Do as page A: id, type slot, flag and setter. No null guard: the game's own title code (SeqA_CreateTitle 0x18b9e5b) calls the same
    #     setter on 0x45e without one, so the object exists in this context.
    TITLE_OBJ_TYPE = 0x289FAA8
    for look, cmp, flag, call, on in ((0x19DB816, 0x19DB847, 0x19DC479, 0x19DC483, True),
                                     (0x19DE904, 0x19DE932, 0x19DE941, 0x19DE948, False)):
        when = "opens" if on else "closes"
        site("core", look, bytes.fromhex("BE6D000000"), bytes.fromhex("BE5E040000"),
             "title page B %s: look up Happy Dungeons title object 0x45e instead of Happy Wars 0x6d" % when)
        old = text[cmp:cmp + 7]
        assert old[:3] == bytes.fromhex("483B05") and cmp + 7 + struct.unpack("<i", old[3:])[0] == 0x289F420
        site("core", cmp, old, b"\x48\x3B\x05" + struct.pack("<i", TITLE_OBJ_TYPE - (cmp + 7)),
             "title page B %s: check the title object type 0x289faa8 (page A) instead of 0x289f420" % when)
        site("core", flag, bytes.fromhex("BE10000000"), bytes.fromhex("BE10800000"),
             "title page B %s: flag 0x8010 (page A) instead of 0x10" % when)
        site("core", call, b"\xE8" + struct.pack("<i", 0x1880320 - (call + 5)), b"\xE8" + struct.pack("<i", 0x18DEA10 - (call + 5)),
             "title page B %s: set the flag with HdTitleObj_SetFlag 0x18dea10 (page A) instead of 0x1880320" % when)
    # 2. title delivery. v1.15 never calls the request's update (0x9238a0: no call or pointer to it anywhere), so
    #    the request object 0x5071f18 never reports done and page B waits on "Connecting" forever. Answer the
    #    three checks in the delivery job's step 0x231 (0x9977b0): done, no error, no data. The job then goes
    #    to state 6 (0x998c80), which with no error flags resets to idle without a dialog.
    # Maintenance / service end. maintenance.bres has an enabled entry MAINTENANCE_190411 (2019-04-11 07:00 to
    # 2119-04-11 07:00, MaintenanceTextId Dialog_ServiceEnd_Title, TransitionTextId Dialog_ServiceEnd_ReturnTitle).
    # 0x9f2790(table) walks the entries and returns the first one 0x9f25c0 says is enabled and inside its date window
    # (the game's clock, 0xa684c0), else null. Its only callers: the hub child page 0x1b28a90 (0x1b291e8, 0x1b296df:
    # shows the service-end dialog and returns to the title) and 0x18dca50. Table getter: 0x5669d0.
    site("core", 0x9F2790, bytes.fromhex("554889E541574156"), bytes.fromhex("31C0C3"),
         "maintenance: no maintenance window is ever active (service-end date check)")
    # Telemetry (analytics events to "%sapi/TelemetryEntity"). Object *0x50c07d8 (0x40528 bytes, ctor 0x956450),
    # event buffer at +0x403d0. All 118 event functions call 0x957210 ("begin event") and drop the event when it
    # returns false. On entering the lobby, 0x957210 -> 0x956a50 -> 0x946d20 writes a header through the table
    # pointer *0x50c07e0, which nothing in the eboot ever sets, and the game crashed (null + 0x40). Events now never
    # begin, so nothing is recorded and nothing is sent.
    site("core", 0x957210, bytes.fromhex("554889E541574156"), bytes.fromhex("31C0C3"),
         "telemetry: never begin an event (crashed in the lobby on a table that is never set)")
    # 10. PSN session for invitations (lobby part). On entering a quest lobby, the invitation manager's worker thread
    # 0xd7aee0 runs command 1: 0xe2f880 builds the session JSON (sessionType, sessionName, sessionMaxUser,
    # sessionPrivacy ...) and sends POST /v1/sessions through libSceNpWebApi, then reads sessionId. Without PSN it fails;
    # after its retries the result goes to 0xd7a870, which for command 1 with an error sets the network manager's error
    # kind to 1 (0x8badb0); the session flow 0x987ba0 turns that into session error 12, and the quest lobby page
    # 0x18db040 leaves the room and shows Dialog_Error_Network_Common. 0xe2f880 now returns 0 (success) without sending
    # anything: the session id stays empty (it is only for PSN invitations), and the success path goes on to
    # publish it with SetRoomDataInternal (0x8cb780), which the offline lobby answers. Only caller: 0xd7b79c.
    # (In "core", not "lobby": the delivered-data loader below lives in this function's now unreachable body.)
    site("core", 0xE2F880, bytes.fromhex("554889E541574156"), bytes.fromhex("31C0C3"),
         "PSN invitation session: create succeeds without PSN (its failure kicked you out of the quest lobby)")
    to_server = lambda at, name: b"\xE8" + struct.pack("<i", online.KEPT_JUMPS[name] - (at + 5))          # online edition: event files from the server (events_from_server.c)
    site("core", 0x9977B0, bytes.fromhex("E85BBFF8FF"), to_server(0x9977B0, "ev_done") if on_config else bytes.fromhex("B001909090"), "title delivery: request done")
    site("core", 0x9977B9, bytes.fromhex("E872BFF8FF"), bytes.fromhex("31C0909090"), "title delivery: no error")
    # 11. Delivered data from files (delivered_data_from_files.c): "has data?" fills the delivery's slots from
    # /download0/serverdata/ (next to the saves) and answers whether any file was found. With data the job goes on
    # through its own states 3, 4 and 5 as after a download. With no files: as before, no data.
    dl_code, dl = build_dl()
    assert CAVE_DL + len(dl_code) <= 0xE2FD90, "delivered_data_from_files.c is %d bytes too big" % (CAVE_DL + len(dl_code) - LOGIN_CAVE)
    assert text[0xE2F880 + 3:CAVE_DL_END] != b"\0" * (CAVE_DL_END - 0xE2F883)
    line("core", CAVE_DL, dl_code, "delivered data: shops, Happy Cards, events from serverdata files (code cave)")
    site("core", 0x9977CD, bytes.fromhex("E84EBFF8FF"), to_server(0x9977CD, "ev_has_data") if on_config else b"\xE8" + struct.pack("<i", dl["dl_entry"] - (0x9977CD + 5)),
         "title delivery: has data = files found in /download0/serverdata")
    # The job keeps its own states 3 and 4 (removed shortcut: state 3 -> 5). State 3 is not a download (it
    # never touches the request): it unloads the old delivered text (0x873300, waits on 0x873310), releases the old
    # delivered packs (0x154500 tag 130000), resets the event manager, empties the picture table and makes the job's
    # buffer; state 4 reloads the game environment settings and lets the dispatcher take the pictures (+0x11). Without
    # them every delivery after the first (any return to title, and the boot step plus page B each boot) loaded the
    # text over the old one, which the text manager refuses: Happy Card names and other delivered text were lost.
    # 12. Saved settings at load. Page B's apply step 0x19ded80 (its step +0x90, after the save is loaded) takes the
    # volumes and brightness from the options record 0x4edca0(*0x4f797f0, user), which nothing fills in v1.15, so they
    # come out as 0 (volume 0, brightness at its floor) and the control settings (camera move direction, at 0x4fda684)
    # are never applied. v1.11 / v1.15 page A's step 0x1a2a230 takes them from the save's system data
    # (0x4f0fa0(user)): control setting byte +0x8+0x1c -> 0x54d9d0(0x4fda684), volumes +0xc/+0x10/+0x14 -> 0xa59c70,
    # flag +0x39 -> 0x108b20(0x394eb90), brightness +0x3c -> 0x5245c0. Page B's block (0x19dee6d-0x19def2f) now
    # jumps to a copy of page A's block (cave CAVE_SET), which then continues at 0x19def2f.
    set_code = settings_cave(text)
    assert CAVE_SET + len(set_code) <= 0xE30530
    line("core", CAVE_SET, set_code, "saved settings: page A's apply block, for page B (code cave)")
    site("core", 0x19DEE6D, bytes.fromhex("418B76184889DFE827EEB0FE"),
         b"\xE9" + struct.pack("<i", CAVE_SET - (0x19DEE6D + 5)) + b"\x90" * 7,
         "saved settings: apply the save's settings (volumes, brightness, camera/controls) at load, as page A did")

    # 14. Happy Jewels. The jewel balance is the PSN entitlement "HJEWEL" (service, consumable): use_limit - use_count.
    # The entitlement manager (object r13 in 0xd63ba0, response buffer +0xe0, length +0x10e0) fetches it with 0xd64350
    # (rdi manager, esi user, edx mode 0 = by id with consume refresh, 1 = by id, rcx error flag, r8d id) which calls
    # sceNpWebApiCreateRequest ("sdk:entitlement", GET /v1/users/me/entitlements/HJEWEL?service_label=0) and reads the
    # body, then parses it with 0xd646d0 (rdi manager, rsi record, edx mode; JSON keys entitlement_type, is_consumable,
    # id, active_date, use_count, use_limit; returns the number of records, negative on error). Offline the request
    # fails (log: CreateRequest, then libSceErrorDialog) and the game shows "Information could not be retrieved from
    # PlayStation Store. Happy Jewels cannot be played at this time." at the title and in the top menu. shadPS4 also
    # stubs libSceJson2 (every call returns 0), so the parse would not work there anyway. Both functions are replaced
    # in place: the fetch just reports a one-byte body (success); the parser fills the record itself: type 1 (service),
    # flags word 0x0100 (is_consumable), use_count 0 at +0x40 and use_limit JEWELS at +0x44. The balance is use_limit
    # (+0x44): Sony's consumable use_limit is the remaining amount and a consume lowers it; the original parser's
    # update branch (mode > 0 = the consumed amount) adds the drop in use_limit to the local use_count (+0x40).
    # So: mode 0 (read) fills an empty record (type 0) only, and keeps a filled one, so a refresh never gives spent
    # jewels back; mode n > 0 (consume n) does what the server's answer would: limit -= n (not below 0), count += n.
    # The record's id string (+0x8) and active date (+0x30) are left as they were. The parser is happy_jewels.c (jw_parse,
    # built into the fetch's now unused body): it also keeps the balance in the file <save prefix>jewels, so spent
    # jewels stay spent after a restart (first start, or no/damaged file: JEWELS).
    prologue = bytes.fromhex("554889E541574156")
    jw_code, jw = build_jw()
    jw_to = online.JEWEL_JUMPS if on_config else jw          # online edition: the server keeps the balance (jewels_kept_by_server.c)
    # The fetch jumps to jw_fetch (one-byte body as before, and it notes the user for per-player jewels)
    fetch = b"\xE9" + struct.pack("<i", jw_to["jw_fetch"] - (0xD64350 + 5))
    assert JW_CAVE + len(jw_code) <= JW_CAVE_END, "happy_jewels.c is %d bytes too big" % (JW_CAVE + len(jw_code) - JW_CAVE_END)
    assert text[0xD64350:0xD64358] == prologue and text[0xD646D0:0xD646D8] == prologue
    own = "core" if on_config else "jewels"                  # online they belong to the game going online: no switch of their own
    site(own, 0xD64350, text[0xD64350:0xD64350 + len(fetch)], fetch,
         "entitlement request: jw_fetch (succeed locally, no PSN WebAPI call; note whose jewels)")
    line(own, JW_CAVE, jw_code, "Happy Jewels: parts/happy_jewels.c, balance per player in %sjewels_<account> (code cave)"
         % ls.PREFIX.decode())
    site(own, 0xD646D0, text[0xD646D0:0xD646D5], b"\xE9" + struct.pack("<i", jw_to["jw_parse"] - (0xD646D0 + 5)),
         "entitlement parse: jw_parse (saved balance, first time %d Happy Jewels; no JSON)" % JEWELS)

    # 3 + 4 + 5. caves (all in "core": they do nothing until a stub is routed to them)
    stub = 0x1DA57D0
    assert text[stub:stub + 2] == b"\xFF\x25"
    CHECK_CB_GOT = stub + 6 + struct.unpack_from("<i", text, stub + 2)[0]
    save_code, save_entry = ls.build()
    # console_users_signed_in.c goes at the end of dead title page A
    us_code, us = build_users(NT_CAVE_END - 0x800)
    us_cave = (NT_CAVE_END - len(us_code)) & ~15
    us_code, us = build_users(us_cave)
    assert us_cave + len(us_code) <= NT_CAVE_END
    if on_config:                    # the online edition (online_edition.py)
        on = online.Online(build_c, HERE, "_ps4" if ps4 else "", STATE, text)
        on.account(us, save_entry)
        m2_code, m2 = build_m2(on.sym["ma_me"], "_online")
        on.rest(m2, jw, dl, ls.PREFIX.decode())
        on.lines(line, site, on_config)
        poll = on.sym["mo_poll"]
    else:
        m2_code, m2 = build_m2(us["us_me"])
        poll = m2["m2_poll"]
    np_code, np_entry, names = np_caves(poll, us)
    assert CAVE_SAVE + len(save_code) <= 0x27B5740 and CAVE_NP + len(np_code) <= CAVE_MD
    assert M2_CAVE + len(m2_code) <= M2_CAVE_END, "offline_matching_server.c is %d bytes" % len(m2_code)
    assert not any(text[TEXT_SIZE - 0x10:])
    line("core", CAVE_SAVE, save_code, "saves: files in %s* instead of PSN cloud slots (code cave)" % ls.PREFIX[:-4].decode())
    line("core", CAVE_NP, np_code, "PSN: every console user signed in as themselves (code cave)")
    line("core", us_cave, us_code, "PSN: per-user online ID, account and sign-in: parts/console_users_signed_in.c (code cave)")

    # Movies (part "shadmovie", shadPS4 only): the movie update takes one audio frame per game frame and shadPS4's clock for movies follows the frames taken,
    # so above 30 fps movies played too fast. movie_real_time_speed.c takes them at real-time pace instead.
    mv_cave = 0x27B5800
    mv_code, mv = build_c(*files("movie_real_time_speed"), mv_cave, "mv_",
                          "hd_state = %#x; clk_gettime = %#x; av_audio = 0x1DA6240; av_video = 0x1DA6250;" % (STATE, 0x1DA5AF0))
    assert mv_cave + len(mv_code) <= 0x27B59E0, "movie_real_time_speed.c is %d bytes too big" % (mv_cave + len(mv_code) - 0x27B59E0)
    line("shadmovie", mv_cave, mv_code, "movies: video frames at real time, parts/movie_real_time_speed.c (code cave)")
    site("shadmovie", 0xC55147, b"\xE8" + struct.pack("<i", 0x1DA6240 - (0xC55147 + 5)),
         b"\xE8" + struct.pack("<i", mv["mv_audio"] - (0xC55147 + 5)),
         "movie update: sceAvPlayerGetAudioData through mv_audio (movies follow real time)")
    site("shadmovie", 0xC55157, b"\xE8" + struct.pack("<i", 0x1DA6250 - (0xC55157 + 5)),
         b"\xE8" + struct.pack("<i", mv["mv_video"] - (0xC55157 + 5)),
         "movie update: sceAvPlayerGetVideoDataEx through mv_video (each frame when real time reaches it)")
    line("core", M2_CAVE, m2_code, "offline lobby: parts/offline_matching_server.c (code cave)")
    md_code, md_entry = md_cave()
    line("core", CAVE_MD, md_code, "title: delivery, then master data, before the save step, as Happy Dungeons' own title did (code cave)")
    no_branch_into(text, PAGEB_STATE3 + 1, 6)
    site("core", PAGEB_STATE3, bytes.fromhex("4983C7084989DD"),
         b"\xE9" + struct.pack("<i", md_entry - (PAGEB_STATE3 + 5)) + b"\x90\x90",
         "title page B, state 3 (save load): first the delivery and the master data (page A states 0xe and 0x10)")
    lg_code, lg = login_cave()
    line("core", LOGIN_CAVE, lg_code, "title: daily login after the Happy Jewels check, as Happy Dungeons' own title did (code cave)")
    assert LOGIN_CAVE + len(lg_code) <= LOGIN_CAVE + 0x2E0, "login cave runs into the pictures cave"
    pa_cave = (LOGIN_CAVE + len(lg_code) + 15) & ~15
    pa_code = pagea_setup_cave(pa_cave)
    assert pa_cave + len(pa_code) <= LOGIN_CAVE + 0x2E0
    line("core", pa_cave, pa_code, "title page B setup: page A per-visit steps (message, model cache, dungeon manager stop, seen flags, boot step again) (code cave)")
    assert text[PAGEB_SETUP_END - 3:PAGEB_SETUP_END] == bytes.fromhex("4C89F7")      # rdi = page, kept by the cave
    no_branch_into(text, PAGEB_SETUP_END + 1, 10)
    site("core", PAGEB_SETUP_END, bytes.fromhex("41C786400100000000A040"),
         b"\xE9" + struct.pack("<i", pa_cave - (PAGEB_SETUP_END + 5)) + b"\x90" * 6,
         "title page B setup: first the steps page A did at this point on every visit to the title")
    no_branch_into(text, PAGEB_STATE9 + 1, 8)
    site("core", PAGEB_STATE9, bytes.fromhex("418B7E10BE04000000"),
         b"\xE9" + struct.pack("<i", lg["entry"] - (PAGEB_STATE9 + 5)) + b"\x90" * 4,
         "title page B, state 9 entry: a running login waits here instead of a new Happy Jewels check")
    # The type slot was typed in by hand as 0x28A0FA8 (wrong; the message never counted as up).
    # Read it from page B own check instead of trusting the constant.
    assert text[PAGEB_MSG_TYPE_CMP:PAGEB_MSG_TYPE_CMP + 3] == bytes.fromhex("483B05")
    assert PAGEB_MSG_TYPE_CMP + 7 + struct.unpack("<i", text[PAGEB_MSG_TYPE_CMP + 3:PAGEB_MSG_TYPE_CMP + 7])[0] == DIALOG_TYPE
    # The login start sets [page+0x130] = 9 so the next frame enters state 9 at its top (the entry hook).
    # Check that page B's state jump table (0x19db201: lea rcx,[rip+x]; index = state + 1) sends 9 to PAGEB_STATE9,
    # and that the dispatch reads its place from [r14+0x130].
    _jt_lea = 0x19DB201
    assert text[0x19DB1DD:0x19DB1E4] == bytes.fromhex("418B86") + struct.pack("<I", PAGEB_RESUME)
    assert text[_jt_lea:_jt_lea + 3] == bytes.fromhex("488D0D")
    _jt = _jt_lea + 7 + struct.unpack("<i", text[_jt_lea + 3:_jt_lea + 7])[0]
    assert _jt + struct.unpack("<i", text[_jt + 4 * 10:_jt + 4 * 10 + 4])[0] == PAGEB_STATE9
    no_branch_into(text, PAGEB_JEWELS_DONE + 1, 7)
    assert text[PAGEB_JEWELS_DONE + 4:PAGEB_JEWELS_DONE + 8] == struct.pack("<i", PAGEB_SAVE_STEP - (PAGEB_JEWELS_DONE + 8))
    site("core", PAGEB_JEWELS_DONE, bytes.fromhex("4188C7E9") + bytes(text[PAGEB_JEWELS_DONE + 4:PAGEB_JEWELS_DONE + 8]),
         b"\xE9" + struct.pack("<i", lg["start"] - (PAGEB_JEWELS_DONE + 5)) + b"\x90" * 3,
         "title page B, state 9: after the Happy Jewels check, the daily login (page A state 0x12), then the save write")
    # select() nfds (same bug and fix as v1.11's "Network: select() checks the game's socket"). The game's only
    # select() call (wrapper 0x8f5d20, socket fd at [r14]) passes nfds 0 (0x8f5e57 `xor edi,edi`). The PS4 ignores
    # nfds; shadPS4 honours it, so the game's P2P socket never reads writable and the game never sends a packet
    # (v1.11, https://github.com/Takoroka/HappyDungeons-PS4/blob/0a1590c/PLAN.md: lobby members shown without a character, then "continuous communication cannot be
    # maintained"). The cave passes nfds = fd + 1. Same on a real PS4, where nfds is ignored.
    sel_cave = CAVE_MD + 0x180
    sel_code = (bytes.fromhex("418B3E" "FFC7" "4883EC08") + b"\xE8" + struct.pack("<i", 0x1DA5D20 - (sel_cave + 9 + 5))
                + bytes.fromhex("4883C408" "C3"))
    assert CAVE_MD + len(md_code) <= sel_cave and sel_cave + len(sel_code) <= 0x27B7C00
    line("lobby", sel_cave, sel_code, "select(): nfds = socket fd + 1 (code cave)")
    site("lobby", 0x8F5E57, bytes.fromhex("31FFE8C2FE4A01"),
         b"\xE8" + struct.pack("<i", sel_cave - (0x8F5E57 + 5)) + b"\x90\x90",
         "select(): pass nfds = fd + 1 instead of 0 (P2P socket never looked writable in shadPS4)")

    routes = dict(np_entry)
    routes[0x1DA6060] = save_entry["get"]; names[0x1DA6060] = "sceNpTusGetDataA -> local file"
    routes[0x1DA6070] = save_entry["set"]; names[0x1DA6070] = "sceNpTusSetDataA -> local file"
    routes[0x1DA6040] = save_entry["del"]; names[0x1DA6040] = "sceNpTusDeleteMultiSlotDataA -> local file"
    part = {s: ("core" if s in CORE_STUBS else "signin") for s in routes}
    for s, (fn_name, name) in M2_ROUTES.items():
        assert s not in routes
        routes[s] = m2[fn_name]; names[s] = name; part[s] = "lobby"
    if on_config:
        assert set(online.ROUTES) <= set(routes) and not set(online.NEW_ROUTES) & set(routes)
        for s, (fn_name, name, key) in {**online.ROUTES, **online.NEW_ROUTES}.items():
            assert part.get(s, key) == key
            routes[s] = on.sym[fn_name]; names[s] = name; part[s] = key
    for s in sorted(routes):
        assert text[s:s + 2] == b"\xFF\x25", "not an import stub: %#x" % s
        line(part[s], s, b"\xE9" + struct.pack("<i", routes[s] - (s + 5)), "stub %#x %s" % (s, names[s]))

    # shadPS4 workaround (part "shadfix"): the light renderer (vtable 0x27b8a70, shaders loaded in 0xf1d0 from the
    # names at 0x27b8a00) queues one callback per light kind in 0x10080. 0x102c0 is the "A" kind, drawn by 0x107c0
    # with VSDeferredALight_ + GSDeferredALight_ (es 0x8734dbbd / gs 0xa4a54884), the pair shadPS4 crashes on.
    site("shadfix", 0x102C0, bytes.fromhex("4889F8"), bytes.fromhex("C39090"),
         "light renderer: skip ALight draws (GSDeferredALight_ geometry shader crashes shadPS4)")

    out = ['<?xml version="1.0"?>', "<Patch>", "    <TitleID>", "        <ID>CUSA09120</ID>", "    </TitleID>"]
    off = {online.SOLO_PART[0]}
    leave = {"shadfix"} | ({"shadmovie"} if ps4 else set()) | (set() if "--offline-lobby" in sys.argv else off)          # shadfix: with the game fixes
    for key, name, note in parts:
        if key in leave:
            continue
        out.append('    <Metadata Title="Happy Dungeons" Name="%s" Author="Happy Dungeons Resurrected" Note="%s" '
                   'PatchVer="0.3" AppVer="01.15" AppElf="eboot.bin" '
                   'isEnabled="%s">' % (name, note, "true"))
        out += ["        <PatchList>"] + lines[key] + ["        </PatchList>", "    </Metadata>"]
    xml = one.join("\n".join(out + ["</Patch>"]) + "\n")
    name = "CUSA09120.xml"
    if ps4:
        with open(os.path.join(HERE, "..", "shadps4", "HappyDungeonsGameFixes115", "HappyDungeons_v115_game_fixes.xml"), encoding="utf-8") as f:
            fixes = [p for p in one.PART.findall(f.read()) if one.field(p, "Name") != one.LIGHTS]
        xml = xml.replace("</Patch>", "".join(fixes) + "</Patch>")
        to = option.get("out") or os.path.join(HERE, "made")
    else:
        kind = "Online" if on_config else "Offline"
        name = "HappyDungeons_v115_%s.xml" % kind.lower()
        to = os.path.join(option.get("out") or os.path.join(HERE, "made"), "HappyDungeons%s115" % kind)
    os.makedirs(to, exist_ok=True)
    with open(os.path.join(to, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    if not ps4:
        with open(os.path.join(to, "files.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write('{"%s": ["CUSA09120"]}' % name)
    print("Made: " + os.path.join(to, name))


if __name__ == "__main__":
    main()
