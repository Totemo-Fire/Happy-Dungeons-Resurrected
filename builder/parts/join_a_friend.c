/* Joining a friend's lobby, and showing the code of one's own, without PSN (see online_lobby_client.c).
 *
 * The player presses Join on the server's web page; the server tells the game (INVITE). The game then gets what the
 * PS4 sends when somebody accepts an invitation: the system event 0x10000002 with a session name and the user
 * (handler 0xd7bb30: name at +4, user at +0x90). The invitation manager's worker (0xd7aee0, command 4) asks PSN for
 * the data behind the name (0xe31740); fr_session_data answers that instead. From there on it is the game's own code:
 * its checks (tutorial, a quest running), its messages and the join.
 *
 * The invite button opens the PS4's invitation dialog, which needs PSN. The same calls open a message box here that
 * shows the lobby's code. With shadPS4's login its own invitation window opens instead: the player picks friends there, our server passes it on
 * (server/shadnet.py), and shadPS4 of the friend asks them and sends the event above by itself.
 */
#include "online_config.h"

extern s32 (*const got_status)(s32 *status) HID;                  /* the real functions, through the import table */
extern s32 (*const got_event)(void *event) HID;
extern s32 u_initial(s32 *user) HID;
extern u64 mo_take_invite(int take) HID;
extern const char *mo_code(void) HID;
extern u64 mo_room(void) HID;
extern Link *mo_start(void) HID;
extern u64 sp_who(char *name) HID;                                /* sign_in_with_shadps4.c */
extern s32 (*const got_invite_init)(void) HID;                    /* the real sceInvitationDialog..., through the import table */
extern s32 (*const got_invite_open)(const void *param) HID;
extern s32 (*const got_invite_status)(void) HID;
extern s32 (*const got_invite_term)(void) HID;
extern s32 d_init(void) HID;                                      /* sceMsgDialog... */
extern s32 d_open(const void *param) HID;
extern s32 d_status(void) HID;
extern s32 d_term(void) HID;
extern const u32 *const hd_lobbyver HID;                          /* *0x4fbc8d8: the first field of the session data */

static void zero(void *p, u32 n) { u8 *b = p; while (n--) *b++ = 0; }

/* the name of a lobby as a PSN session: HD and its number */
static void session_name(char *t, u64 room) {
    t[0] = 'H';
    t[1] = 'D';
    for (int i = 0; i < 16; i++) t[2 + i] = "0123456789abcdef"[room >> (60 - 4 * i) & 15];
}

/* sceSystemServiceGetStatus: events waiting (first field) */
API s32 fr_status(s32 *status) {
    s32 r = got_status(status);
    if (!r && status && mo_take_invite(0)) (*status)++;
    return r;
}
/* sceSystemServiceReceiveEvent */
API s32 fr_event(u8 *event) {
    u64 room = event ? mo_take_invite(1) : 0;
    if (!room) return got_event(event);
    zero(event, 0x100);
    *(u32 *)event = 0x10000002;                                   /* session invitation accepted */
    session_name((char *)event + 4, room);
    u_initial((s32 *)(event + 0x90));
    return 0;
}

/* 0xe31740(session object, session name, user): the data its creator put behind the name (0x8cbf90 makes it, 0xd7a870
   reads it): a number of the game's, the lobby, and its password. The server lets in who it invited, without one. */
API s32 fr_session_data(u8 *session, const char *name, s32 user) {
    u64 room = 0;
    (void)user;
    if (!name || name[0] != 'H' || name[1] != 'D') return (s32)0x80A4FFFD;   /* the game's own "no name" result */
    for (int i = 2; i < 18; i++) {
        u8 c = (u8)name[i];
        u8 v = c >= '0' && c <= '9' ? (u8)(c - '0') : c >= 'a' && c <= 'f' ? (u8)(c - 'a' + 10) : 16;
        if (v > 15) return (s32)0x80A4FFFD;
        room = room << 4 | v;
    }
    *(u32 *)(session + 0x2ee8) = hd_lobbyver ? *hd_lobbyver : 0;
    *(u64 *)(session + 0x2ef0) = room;
    *(u64 *)(session + 0x2ef8) = 0;
    session[0x2f00] = 0;
    return 0;
}

/* ---- the invite button ---- */

typedef struct { s32 button, pad; const char *msg; void *buttons; u8 reserved[24]; } UserMsg;
typedef struct {
    u64 base_size; u8 reserved[36]; u32 magic;                    /* SceCommonDialogBaseParam */
    u64 size; s32 mode, pad; const UserMsg *user_msg; void *progress, *system; s32 user; u8 reserved2[40]; s32 pad2;
} MsgParam;
_Static_assert(sizeof(MsgParam) == 0x88 && sizeof(UserMsg) == 0x30, "SceMsgDialogParam");

/* The game's own parameters (0xd7a220, 0xd7a0b0) are right for a real window but for the session: the message, a list of friends to pick from, 3 at most.
 * At +0x48 they lead to the message (+0) and the session's name (+8, 48 bytes). Made on the game's stack for this one call. */
static s32 open_invitation(u8 *param) {
    char name[48];
    u64 room = mo_room();
    const char **what = *(const char ***)(param + 0x48);
    if (!room || !what) return -1;
    const char *was = what[1];
    zero(name, sizeof name);
    session_name(name, room);
    what[1] = name;
    u_initial((s32 *)(param + 0x38));
    s32 r = got_invite_open(param);                               /* it keeps a copy of all */
    what[1] = was;
    return r;
}

API s32 fr_dialog_init(void) {
    Link *l = with_login() ? mo_start() : 0;
    if (l) l->dialog = sp_who(0) && mo_room() && got_invite_init() >= 0;
    return l && l->dialog ? 0 : d_init();
}
API s32 fr_dialog_open(void *param) {
    static const char with[] = "Lobby code: ........\n\nFriends can join on the web page of the online server: "
                               "they choose your lobby there, or enter this code.";
    static const char without[] = "This lobby is not online, so nobody can join it.";
    char text[sizeof with];
    const char *code = mo_code();
    UserMsg m;
    MsgParam p;
    if (with_login()) {
        Link *l = mo_start();
        if (l && l->dialog) {
            s32 r = open_invitation(param);
            if (r >= 0) return r;
            got_invite_term();                                    /* it does not open: our message after all */
            l->dialog = 0;
            if ((r = d_init()) < 0) return r;
        }
    }
    for (u32 i = 0; i < sizeof with; i++) text[i] = with[i];
    for (int i = 0, end = 0; i < 8; i++) {
        if (!code[i]) end = 1;
        text[12 + i] = end ? ' ' : code[i];
    }
    zero(&m, sizeof m);
    zero(&p, sizeof p);
    m.msg = code[0] ? text : without;
    p.base_size = 0x30;
    p.magic = (u32)(u64)&p + 0xC0D1A109u;
    p.size = sizeof p;
    p.mode = 1;                                                   /* a message with an OK button */
    p.user_msg = &m;
    u_initial(&p.user);
    return d_open(&p);
}
static int real(void) { Link *l = with_login() ? mo_start() : 0; return l && l->dialog; }
API s32 fr_dialog_status(void) { return real() ? got_invite_status() : d_status(); }
API s32 fr_dialog_term(void) { return real() ? got_invite_term() : d_term(); }
API s32 fr_dialog_result(void *result) { (void)result; return 0; }   /* the caller has zeroed it: "OK" */
