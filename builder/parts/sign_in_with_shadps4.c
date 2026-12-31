/* Online play with shadPS4's own login, in patches without a player (mo_config.base 0; shadPS4 only, a PS4 has its account in the patch).
 *
 * The emulator signs in to our server by itself: name and password from its user manager, addresses from its shadNet settings (server/shadnet.py).
 * The game then asks it who that is (the real sceNpGetAccountIdA and sceNpGetOnlineId), and asks our server through it (the real sceNpWebApi, which adds
 * the login's token) for the game server's address and a key that works once. With these online_lobby_client.c signs in exactly as a PS4 does.
 *
 * Who the player is gets decided at the first question and stays so until the game ends: the game keeps the number. Without a login the game plays
 * offline, under the names it has offline. */
#include "online_config.h"

extern u8 *volatile psn_libs HID;                /* *0x4fbc860: +0x110 the web API library is ready (byte), +0x114 its number */
extern s32 (*const got_account)(s32 user, u64 *out) HID;         /* the real functions, through the import table: the stubs lead to our own */
extern s32 (*const got_name)(s32 user, char *out) HID;
extern s32 (*const got_web_user)(s32 lib, s32 user) HID;
extern s32 w_request(s32 ctx, const char *group, const char *path, s32 method, const void *content, s64 *id) HID;
extern s32 w_send(s64 id, const void *data, u64 size, void *info) HID;
extern s32 w_read(s64 id, void *buf, u64 size) HID;
extern s32 w_delete(s64 id) HID;
extern s32 u_initial(s32 *user) HID;
extern Link *mo_start(void) HID;                                  /* online_lobby_client.c */
extern int fs_answer(const char *p, u32 *ip, u16 *port) HID;      /* find_server_by_name.c */

#define NOBODY 1

/* the login's number and, if wanted, its name (16 bytes); 0 = not signed in */
API u64 sp_who(char *name) {
    Link *l = mo_start();
    if (!l) return 0;
    if (!l->login) {
        s32 user = -1;
        u64 id = 0, was = 0;
        char own[24] = {0};
        u_initial(&user);
        if (got_account(user, &id) < 0 || id <= NOBODY || got_name(user, own) < 0) id = NOBODY;
        else for (int i = 0; i < 16; i++) l->login_name[i] = own[i];
        __atomic_compare_exchange_n(&l->login, &was, id, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    u64 id = l->login;
    if (id <= NOBODY) return 0;
    if (name) for (int i = 0; i < 16; i++) name[i] = l->login_name[i];
    return id;
}

static int hex(char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1; }

/* "HD1 <a.b.c.d> <port> <64 hex digits>". 1: the server's place (network order) and the key. On the network thread */
API int sp_key(u8 key[32], u32 *ip, u16 *port) {
    u8 *libs = psn_libs;
    Link *l = mo_start();
    struct { s32 status, pad; char *error; u64 error_size, size; } info = {0, 0, 0, 0, 0};
    char text[128];
    u32 got = 0, at = 4;
    s64 id = 0;
    s32 user = -1, r;
    if (!l || !sp_who(0) || !libs || !libs[0x110]) return 0;
    if (l->web <= 0) {                           /* one for the whole run: a second one for the same player is refused */
        u_initial(&user);
        l->web = got_web_user(*(s32 *)(libs + 0x114), user);
        if (l->web <= 0) return 0;
    }
    if (w_request(l->web, "userProfile", "/v1/users/me/happydungeons/key", 0, 0, &id) < 0) return 0;
    r = w_send(id, 0, 0, &info);
    if (r >= 0 && info.status == 200)
        while (got < sizeof text - 1 && (r = w_read(id, text + got, sizeof text - 1 - got)) > 0) got += (u32)r;
    w_delete(id);
    text[got] = 0;
    if (!got || !fs_answer(text, ip, port)) return 0;
    for (int blanks = 0; blanks < 1; at++) blanks += text[at] == ' ';       /* fs_answer has seen both numbers */
    while (text[at] >= '0' && text[at] <= '9') at++;
    if (text[at++] != ' ' || at + 64 > got) return 0;
    for (int i = 0; i < 32; i++) {
        int a = hex(text[at + 2 * i]), b = hex(text[at + 2 * i + 1]);
        if (a < 0 || b < 0) return 0;
        key[i] = (u8)(a << 4 | b);
    }
    return 1;
}
