/* Saves kept by the online server, in patches with an online account (server/saves.py, PROTOCOL.md).
 *
 * The game's save thread (0xa6ba60) reads and writes five places through sceNpTusGetDataA, SetDataA and DeleteMultiSlotDataA. Every place has a copy on the device, in files of its own,
 * beside those of the offline edition (the save cave, local_save_builder_v111.py): under the online account's number, and with the server's number in the place.
 *   Reading: once for each visit to the title screen the copy is first brought to what the server has. Without the server the copy is what counts.
 *   Writing: into the copy, marked as not sent; then to the server. What could not be sent goes with the next save or at the next visit to the title screen.
 * If another device has played meanwhile the server decides (saves.py): the newer save counts, the other is kept there as a backup. While somebody plays, the copy is never replaced
 * under them: only a visit to the title screen brings in another device's save.
 * On shadPS4 there is no account without a login; if one was used before, its copy goes on.
 * All of this runs on the save thread, so no picture waits. The game gives a save job about 30 seconds. */
#include "kept_by_server.h"

extern u64 ma_local(u64 account) HID;            /* online_account.c: the offline account number of the same player, its low half is the console user */
extern u64 ma_of(u64 own, s32 user) HID;         /* the online account number of a console user */
extern s32 u_initial(s32 *user) HID;
#define TUS(name) extern u64 name(u64, u64, u64, u64, u64, u64, u64, u64, u64, u64) HID;
TUS(save_get) TUS(save_set) TUS(save_del)        /* the save cave; account second, place third */

#define PLACES 5
#define MOST (512u << 10)
#define MAGIC_LAST 0x4C534448u                   /* "HDSL" */
#define MAGIC_KEPT 0x4B534448u                   /* "HDSK" */
#define LAST 0xF0                                /* places of our own: the player's last account and server, under the offline number */
#define KEPT 0xF1                                /* and how the copy stands to the server */
enum { TAKEN, OLDER, SEND_ALL };

typedef struct { u32 magic, server; u64 own; } Last;
typedef struct { u32 magic, rev, dirty, zero; u64 changed; } Kept;     /* rev: the server's number of what we have, 0 = never had it; dirty: places not sent */
typedef struct { u32 used, visit, met, apart; u64 offline; Last last; Kept kept; } Seat;       /* met: the server answered in this run; apart: what is played now is only a backup for the server */
typedef struct { u32 server, rev, size[PLACES], crc[PLACES]; } Head;

static u32 now_ms(void) {
    u64 t[2] = {0, 0};
    clk_gettime(4, t);
    return (u32)(t[0] * 1000 + t[1] / 1000000);
}
static u64 now_s(void) {
    u64 t[2] = {0, 0};
    clk_gettime(0, t);
    return t[0];
}

/* ---- questions with big answers ---- */

static void hold(Get *g) { while (__atomic_exchange_n(&g->lock, 1, __ATOMIC_ACQUIRE)) __builtin_ia32_pause(); }
static void release(Get *g) { __atomic_store_n(&g->lock, 0, __ATOMIC_RELEASE); }

/* a piece of an answer, on the network thread; 0 = broken message */
API int sv_data(Link *l, u32 req, const u8 *b, u32 n) {
    if (n < 8) return 0;
    u32 total = *(const u32 *)b, at = *(const u32 *)(b + 4);
    for (Get *g = l->get; g < l->get + 2; g++) {
        hold(g);
        if (g->req == req && !g->done) {
            n -= 8;
            if (at != g->got || total > g->most || n > total - at) g->done = 2;
            else {
                for (u32 i = 0; i < n; i++) g->buf[at + i] = b[8 + i];
                g->got = at + n;
                if (g->got == total) g->done = 1;
            }
        }
        release(g);
    }
    return 1;
}
HID s32 sv_fetch(Link *l, int who, u16 type, const void *body, u32 n, void *buf, u32 most) {
    Get *g = &l->get[who];
    u32 req = __atomic_add_fetch(&l->get_req, 1, __ATOMIC_ACQ_REL) | 0x80000000u, start = now_ms(), seen = 0;
    s32 r = -1;
    hold(g);
    g->req = req; g->buf = buf; g->most = most; g->got = g->done = 0;
    release(g);
    if (l->phase == 2 && mo_send(type, req, body, n))
        while (!g->done && l->phase == 2 && now_ms() - start < 8000) {
            if (g->got != seen) { seen = g->got; start = now_ms(); }
            k_usleep(4000);
        }
    hold(g);
    if (g->done == 1) r = (s32)g->got;
    g->req = 0;                                  /* nothing is written into buf after this */
    release(g);
    return r;
}
HID int sv_connected(Link *l) {
    u32 start = now_ms();
    while (l->phase != 2) {                      /* the title screen comes while we are still connecting */
        u32 now = now_ms();
        if (l->refused || now - start > 8000 || (!l->phase && now - l->started > 8000)) return 0;
        k_usleep(20000);
    }
    return 1;
}

/* ---- the copy on the device ---- */

static u32 crc32(const u8 *p, u32 n) {
    u32 c = ~0u;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++) c = c >> 1 ^ (0xEDB88320u & -(c & 1));
    }
    return ~c;
}
static s32 read_file(u64 account, u32 place, void *buf, u32 most) {
    s32 r = (s32)save_get(0, account, place, 0, 0, (u64)buf, most, 0, 0, 0);
    return r < 0 ? 0 : r;                        /* no file, or an empty one: no save */
}
static int write_file(u64 account, u32 place, const void *data, u32 n) { return (s32)save_set(0, account, place, n, n, (u64)data, 0, 0, 0, 0) >= 0; }
static s32 user_of(const Seat *s) { return (s32)(u32)s->offline; }
static u64 account_of(const Seat *s) { return ma_of(s->last.own, user_of(s)); }
static u32 place_of(const Seat *s, u32 place) { return s->last.server << 8 | place; }
static u32 guest_of(const Seat *s) {
    s32 first = -1;
    u_initial(&first);
    return user_of(s) == first ? 0 : (u32)user_of(s);
}
static int store(const Seat *s) { return write_file(account_of(s), place_of(s, KEPT), &s->kept, sizeof s->kept); }
static void load(Seat *s) {
    if (read_file(account_of(s), place_of(s, KEPT), &s->kept, sizeof s->kept) == sizeof s->kept && s->kept.magic == MAGIC_KEPT) return;
    s->kept = (Kept){MAGIC_KEPT, 0, 0, 0, 0};
}

/* 0 = this player has no online account, and never had one here: the offline saves */
static Seat *seat_of(Link *l, u64 account) {
    u64 offline = ma_local(account), own = ma_own();
    Seat *s = l ? l->saves : 0, *end = s + 4;
    if (!l) return 0;
    if (!s) {
        if (!(l->saves = s = hd_malloc(4 * sizeof *s))) return 0;
        for (u32 i = 0; i < sizeof *s; i++) ((u32 *)s)[i] = 0;         /* 4 x sizeof / 4 words */
        end = s + 4;
    }
    for (; s < end && s->used && s->offline != offline; s++) {}
    if (s == end) return 0;
    if (!s->used) {
        s->offline = offline;
        if (read_file(offline, LAST, &s->last, sizeof s->last) != sizeof s->last || s->last.magic != MAGIC_LAST) s->last = (Last){MAGIC_LAST, 0, 0};
        if (own && s->last.own != own) s->last = (Last){MAGIC_LAST, 0, own};
        if (s->last.own) {
            write_file(offline, LAST, &s->last, sizeof s->last);
            load(s);
        }
        s->visit = l->visit - 1;
        s->used = 1;
    }
    return s->last.own ? s : 0;
}

/* the server tells its number. What was played before this device knew any server becomes a save not sent */
static int meet(Seat *s, u32 server, u8 *buf) {
    Seat before = *s;
    s->met = 1;
    if (s->last.server == server) return 1;
    s->last.server = server;
    load(s);
    if (!before.last.server && before.kept.dirty && !s->kept.rev && !s->kept.dirty) {
        for (u32 p = 1; p <= PLACES; p++) {
            s32 n = read_file(account_of(s), place_of(&before, p), buf, MOST);
            if (!write_file(account_of(s), place_of(s, p), buf, (u32)n)) return 0;
        }
        s->kept = before.kept;
        s->kept.rev = 0;
        s->kept.dirty = 31;
        if (!store(s)) return 0;
        before.kept.dirty = 0;
        store(&before);
    }
    return write_file(s->offline, LAST, &s->last, sizeof s->last);
}

/* ---- the server ---- */

/* sends what is not sent. TAKEN, OLDER, or -1: no answer */
static int push(Link *l, Seat *s, u8 *buf) {
    struct { u32 guest, rev, age, mask, size[PLACES]; } m = {guest_of(s), s->kept.rev, 0, s->kept.dirty, {0, 0, 0, 0, 0}};
    struct { u32 answer, rev; } a;
    struct { u32 guest, place, at; u8 data[]; } *w = hd_malloc(sizeof *w + PIECE);
    int r = -1;
    u64 now = now_s();
    if (!w) return -1;
    if (now > s->kept.changed) m.age = now - s->kept.changed > 0xffffffffu ? 0xffffffffu : (u32)(now - s->kept.changed);
    for (int turn = 0; turn < 2; turn++) {
        for (u32 p = 1; p <= PLACES; p++) {
            m.size[p - 1] = 0;
            if (!(m.mask >> (p - 1) & 1)) continue;
            u32 n = (u32)read_file(account_of(s), place_of(s, p), buf, MOST);
            m.size[p - 1] = n;
            for (u32 at = 0; at < n;) {
                u32 k = n - at < PIECE ? n - at : PIECE;
                w->guest = m.guest; w->place = p; w->at = at;
                for (u32 i = 0; i < k; i++) w->data[i] = buf[at + i];
                if (l->phase != 2 || !mo_send(SAVE_PUT, 0, w, (u32)sizeof *w + k)) goto out;
                at += k;
            }
        }
        if (sv_fetch(l, FOR_SAVES, SAVE_COMMIT, &m, sizeof m, &a, sizeof a) != sizeof a || a.answer > SEND_ALL) break;
        if (a.answer == SEND_ALL) { m.mask = 31; continue; }
        if (a.answer == TAKEN) s->kept.rev = a.rev;
        r = (int)a.answer;
        break;
    }
out:
    hd_free(w);
    if (r == TAKEN) { s->kept.dirty = 0; store(s); }
    return r;
}

static int ask(Link *l, Seat *s, Head *h, u8 *buf) {
    u32 guest = guest_of(s);
    return sv_fetch(l, FOR_SAVES, SAVES_ASK, &guest, 4, h, sizeof *h) == sizeof *h && h->server && meet(s, h->server, buf);
}

/* at the title screen: our copy becomes what the server has, after sending what it has not */
static void bring(Link *l, Seat *s, u8 *buf) {
    Head h;
    s->apart = 0;
    if (!sv_connected(l)) return;
    for (int turn = 0; turn < 2; turn++) {
        if (!ask(l, s, &h, buf)) return;
        if (!h.rev && s->kept.rev) s->kept.dirty = 31;         /* the server has lost it */
        if (s->kept.dirty) {
            int r = push(l, s, buf);
            if (r != OLDER) return;
            s->kept.dirty = 0;                                 /* the server has ours as a backup; now theirs */
            store(s);
            continue;
        }
        for (u32 i = 0; i < PLACES; i++) {
            u32 p = i + 2 > PLACES ? 1 : i + 2;                /* 1 last: it says which of the others is the newest */
            u32 n = (u32)read_file(account_of(s), place_of(s, p), buf, MOST), size = h.size[p - 1];
            if (n == size && (!n || crc32(buf, n) == h.crc[p - 1])) continue;
            struct { u32 guest, place; } m = {guest_of(s), p};
            if (size && (sv_fetch(l, FOR_SAVES, SAVE_GET, &m, sizeof m, buf, MOST) != (s32)size || crc32(buf, size) != h.crc[p - 1])) return;
            if (!write_file(account_of(s), place_of(s, p), buf, size)) return;
        }
        if (s->kept.rev != h.rev) { s->kept.rev = h.rev; store(s); }
        return;
    }
}

/* after the game has saved */
static void send(Link *l, Seat *s) {
    Head h;
    if (l->phase != 2 || s->apart) return;
    u8 *buf = hd_malloc(MOST);
    if (!buf) return;
    if ((s->met || ask(l, s, &h, buf)) && push(l, s, buf) == OLDER) s->apart = 1;
    hd_free(buf);
}

/* ---- the game's calls ---- */

static int mark(Seat *s, u32 places) {           /* before the copy changes: so a crash in between only sends too much */
    s->kept.dirty |= places;
    s->kept.changed = now_s();
    return store(s);
}

API u64 sv_save_get(u64 a, u64 account, u64 place, u64 d, u64 e, u64 f, u64 g, u64 h, u64 i, u64 j) {
    Link *l = mo_start();
    Seat *s = seat_of(l, account);
    if (!s || (u32)place - 1 >= PLACES) return save_get(a, ma_local(account), place, d, e, f, g, h, i, j);
    if (s->visit != l->visit) {
        u8 *buf = hd_malloc(MOST);
        s->visit = l->visit;
        if (buf) { bring(l, s, buf); hd_free(buf); }
    }
    return save_get(a, account_of(s), place_of(s, (u32)place), d, e, f, g, h, i, j);
}
API u64 sv_save_set(u64 a, u64 account, u64 place, u64 d, u64 e, u64 f, u64 g, u64 h, u64 i, u64 j) {
    Link *l = mo_start();
    Seat *s = seat_of(l, account);
    if (!s || (u32)place - 1 >= PLACES) return save_set(a, ma_local(account), place, d, e, f, g, h, i, j);
    if (!mark(s, 1u << ((u32)place - 1))) return 0x80550801u;
    u64 r = save_set(a, account_of(s), place_of(s, (u32)place), d, e, f, g, h, i, j);
    if ((s32)r >= 0) send(l, s);
    return r;
}
/* (request, account, places, count, option) */
API u64 sv_save_del(u64 a, u64 account, const s32 *places, u64 count, u64 e, u64 f, u64 g, u64 h, u64 i, u64 j) {
    Link *l = mo_start();
    Seat *s = seat_of(l, account);
    u32 all = 0;
    if (!s) return save_del(a, ma_local(account), (u64)places, count, e, f, g, h, i, j);
    for (u32 k = 0; k < (u32)count; k++) if ((u32)places[k] - 1 < PLACES) all |= 1u << (places[k] - 1);
    if (!mark(s, all)) return 0x80550801u;
    for (u32 p = 1; p <= PLACES; p++) if (all >> (p - 1) & 1) write_file(account_of(s), place_of(s, p), "", 0);
    send(l, s);
    return 0;
}
