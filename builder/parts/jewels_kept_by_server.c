/* Happy Jewels kept by the online server, in patches with an online account (see online_lobby_client.c, PROTOCOL.md).
 *
 * The jewel manager asks from a thread of its own: 0xd64350 (request) and 0xd646d0 (reading the answer), one player at
 * a time. happy_jewels.c answers both from a file; with an account in the patch they come here instead:
 *   balance check: the server's number. When the server cannot be reached the check still succeeds, with the last
 *           balance the server told us: a failed check would also stop the daily login (page B state 9).
 *           That number is only for showing (HD_PREFIX "jewels_online_<user>").
 *   spending: only the server can do it. If it cannot be reached or says no, the request fails and the game shows its own
 *           message and gives nothing.
 * The manager tries a failed request again by itself. So each spend has a number, and one without an answer is taken back
 * (spend 0 of that number) before anything else is asked: it counts once or not at all.
 */
#include "online_config.h"

#define ASK_JEWELS 16
#define MAGIC_FILE 0x4F4A4448u                   /* "HDJO" */

extern u8 hd_state[] HID;
extern int jw_fetch(u8 *manager, int user) HID;                   /* happy_jewels.c */
extern int jw_parse(void *manager, u8 *record, int mode) HID;
extern Link *mo_start(void) HID;                                  /* online_lobby_client.c */
extern int mo_send(u16 type, u32 req, const void *body, u32 n) HID;
extern s32 u_initial(s32 *user) HID;
extern s32 clk_gettime(s32 id, u64 *t) HID;
extern s32 k_usleep(u32 us) HID;
extern int k_open(const char *path, int flags, int mode) HID;
extern s64 k_read(int fd, void *buf, u64 size) HID;
extern s64 k_write(int fd, const void *buf, u64 size) HID;
extern int k_close(int fd) HID;

static u32 now_ms(void) {
    u64 t[2] = {0, 0};
    clk_gettime(4, t);
    return (u32)(t[0] * 1000 + t[1] / 1000000);
}

/* one question and its answer; 0 = no answer */
static int tell(Link *l, u32 guest, u32 amount, u64 spend) {
    struct { u32 guest, amount; u64 spend; } m = {guest, amount, spend};
    u32 req = l->asked + 1, start = now_ms();
    l->asked = req;
    if (l->phase != 2 || !mo_send(ASK_JEWELS, req, &m, sizeof m)) return 0;
    while (__atomic_load_n(&l->answered, __ATOMIC_ACQUIRE) != req) {
        if (l->phase != 2 || now_ms() - start > 6000) return 0;
        k_usleep(10000);
    }
    return 1;
}

static int ask(Link *l, u32 guest, u32 amount) {
    u32 start = now_ms();
    if (!l) return 0;
    while (l->phase != 2) {                      /* the first check at the title comes while we are still connecting */
        u32 now = now_ms();
        if (l->refused || now - start > 8000 || (!l->phase && now - l->started > 8000)) return 0;
        k_usleep(20000);
    }
    if (l->undo) {
        if (!tell(l, l->undo_guest, 0, l->undo)) return 0;
        l->undo = 0;
    }
    u64 t[2] = {0, 0}, spend = 0;
    if (amount) {
        clk_gettime(0, t);
        spend = (__builtin_ia32_rdtsc() ^ t[0] << 40 ^ t[1] << 20) | 1;
        l->undo_guest = guest;
        l->undo = spend;
    }
    if (!tell(l, guest, amount, spend)) return 0;
    if (amount) l->undo = 0;
    return l->status == 0;
}

static u32 last_known(u32 user, const u32 *now) {
    static const char name[] = HD_PREFIX "jewels_online_";
    char path[sizeof name + 8];
    u32 b[3] = {0, 0, 0}, i;
    for (i = 0; i < sizeof name - 1; i++) path[i] = name[i];
    for (int k = 28; k >= 0; k -= 4) path[i++] = "0123456789abcdef"[user >> k & 15];
    path[i] = 0;
    int fd = k_open(path, 0, 0);
    if (fd >= 0) {
        if (k_read(fd, b, 12) != 12 || b[0] != MAGIC_FILE || b[2] != ~b[1]) b[0] = b[1] = 0;
        k_close(fd);
    }
    if (now && (!b[0] || b[1] != *now)) {
        b[0] = MAGIC_FILE; b[1] = *now; b[2] = ~*now;
        if ((fd = k_open(path, 0x601, 0666)) >= 0) { k_write(fd, b, 12); k_close(fd); }
    }
    return b[1];
}

/* 0xd64350(manager, user, mode: 0 = spend amount, 1 = balance, error out, amount) */
API int mj_fetch(u8 *manager, int user, int mode, u8 *err, u32 amount) {
    s32 first = -1;
    int r = jw_fetch(manager, user);
    (void)err;                                   /* left alone: with an error there the PS4's own error window opens too */
    if (!configured()) return r;
    Link *l = mo_start();
    if (mode) amount = 0;
    u_initial(&first);
    int ok = ask(l, user == first ? 0 : (u32)user, amount);
    if (l) l->fresh = ok;
    return ok || !amount ? r : -1;
}

/* 0xd646d0(manager, record, amount spent): record as in happy_jewels.c */
API int mj_parse(void *manager, u8 *record, int mode) {
    if (!configured()) return jw_parse(manager, record, mode);
    u32 user = *(u32 *)(hd_state + 0x64), *type = (u32 *)record, *limit = (u32 *)(record + 0x44);
    Link *l = mo_start();
    if (!*type) {
        *type = 1;
        *(u16 *)(record + 4) = 0x0100;
        *(u32 *)(record + 0x40) = 0;
        *limit = last_known(user, 0);
    }
    *(u32 *)(record + 0x40) += (u32)mode;
    if (l && l->fresh) *limit = last_known(user, (const u32 *)&l->balance);
    return 1;
}
