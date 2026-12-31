/* Event files from the online server (events, shops, Happy Cards, pictures), in patches with an online account (server/events.py, PROTOCOL.md).
 *
 * At each visit to the title screen the game asks every frame whether its download is done (0x9977b0) and then whether there is data (0x9977cd). A thread of ours asks the server what is on now,
 * fetches the files that this device does not have yet and keeps them (HD_PREFIX "event_<place>", and "events": the list). Without the server the kept ones count.
 * If the server has none the player's own serverdata folder is used, as in the offline edition (delivered_data_from_files.c).
 * The event packs hold dates of their own, and the game looks at them too. Players with different files do not meet: the game compares a number made from them (lobby number 0x4E). */
#include "kept_by_server.h"

extern u8 hd_delivery[] HID;                     /* the places' table, delivered_data_from_files.c */
extern u32 dl_has_data(u8 *job) HID;
extern int k_open(const char *path, int flags, int mode) HID;
extern s64 k_read(int fd, void *buf, u64 size) HID;
extern s64 k_write(int fd, const void *buf, u64 size) HID;
extern int k_close(int fd) HID;
extern s32 k_thread(void **t, const void *attr, void *(*start)(void *), void *arg, const char *name) HID;

#define PLACES 44
#define MOST (32u << 20)
#define MAGIC_EVENTS 0x56454448u                 /* "HDEV" */
enum { IDLE, BUSY, READY };

typedef struct { u32 size, mark[2]; } About;
typedef struct { u32 magic, server; About file[PLACES]; } List;                /* also the kept list; the server's answer is the same without magic */
typedef struct { List list; About loaded[PLACES]; u8 *old[PLACES]; u32 shown, own; } Events;         /* old: of the visit before, the game may still have used it then; own: the data comes from serverdata */

static void path_to(char *path, const char *name, int place) {
    int n = 0;
    for (const char *s = HD_PREFIX; *s; s++) path[n++] = *s;
    for (; *name; name++) path[n++] = *name;
    if (place >= 0) { path[n++] = (char)('0' + place / 10); path[n++] = (char)('0' + place % 10); }
    path[n] = 0;
}
static int read_all(const char *path, void *buf, u32 n) {
    int fd = k_open(path, 0, 0);
    u32 got = 0;
    if (fd < 0) return 0;
    while (got < n) {
        s64 r = k_read(fd, (u8 *)buf + got, n - got);
        if (r <= 0) break;
        got += (u32)r;
    }
    k_close(fd);
    return got == n;
}
static int write_all(const char *path, const void *data, u32 n) {
    int fd = k_open(path, 0x601, 0666);
    if (fd < 0) return 0;
    s64 r = k_write(fd, data, n);
    k_close(fd);
    return r == (s64)n;
}
static int same(const About *a, const About *b) { return a->size == b->size && a->mark[0] == b->mark[0] && a->mark[1] == b->mark[1]; }

static void bring(Link *l, Events *v) {
    List now;
    char path[64], list[64];
    path_to(list, "events", -1);
    if (!read_all(list, &v->list, sizeof v->list) || v->list.magic != MAGIC_EVENTS)
        for (u32 i = 0; i < sizeof v->list / 4; i++) ((u32 *)&v->list)[i] = 0;
    v->list.magic = MAGIC_EVENTS;
    if (!ma_own() || !sv_connected(l)) return;
    if (sv_fetch(l, FOR_EVENTS, EVENTS_ASK, 0, 0, &now.server, sizeof now - 4) != sizeof now - 4) return;
    v->list.server = now.server;
    for (u32 i = 0; i < PLACES; i++) {
        About *have = &v->list.file[i], *want = &now.file[i];
        struct { u32 place, mark[2]; } m = {i, {want->mark[0], want->mark[1]}};
        if (same(have, want)) continue;
        *have = (About){0, {0, 0}};              /* first out of the list: a file cut short never counts */
        if (!write_all(list, &v->list, sizeof v->list)) return;
        if (!want->size || want->size > MOST) continue;
        u8 *buf = hd_malloc(want->size);
        if (!buf) continue;
        s32 n = sv_fetch(l, FOR_EVENTS, EVENT_GET, &m, sizeof m, buf, want->size);
        path_to(path, "event_", (int)i);
        if (n == (s32)want->size && write_all(path, buf, want->size)) *have = *want;
        hd_free(buf);
        if (n < 0) break;                        /* the connection is gone */
    }
    write_all(list, &v->list, sizeof v->list);
}

static void *work(void *arg) {
    Link *l = arg;
    bring(l, l->events);
    __atomic_store_n(&l->events_at, READY, __ATOMIC_RELEASE);
    return 0;
}

/* in place of the request's "done?" at 0x9977b0, every frame of a visit to the title screen until it says 1 */
API u32 ev_done(void) {
    Link *l = mo_start();
    void *thread;
    if (!l) return 1;
    if (l->events_at == READY) { l->events_at = IDLE; return 1; }
    if (l->events_at == BUSY) return 0;
    l->visit++;                                  /* saves_kept_by_server.c looks at the server again */
    if (!l->events) {
        Events *v = hd_malloc(sizeof(Events));
        if (!v) return 1;
        for (u32 i = 0; i < sizeof *v; i++) ((u8 *)v)[i] = 0;
        l->events = v;
    }
    l->events_at = BUSY;
    if (k_thread(&thread, 0, work, l, "HDEvents") < 0) { l->events_at = IDLE; return 1; }
    return 0;
}

/* in place of the request's "has data?" at 0x9977cd */
API u32 ev_has_data(void) {
    Link *l = mo_start();
    Events *v = l ? l->events : 0;
    char path[64];
    u32 any = 0, kept = 0, before;
    if (!v) return dl_has_data(0);
    for (u32 i = 0; i < PLACES; i++) kept |= v->list.file[i].size;
    for (u32 i = 0; i < PLACES; i++) {
        u8 *place = hd_delivery + 0x450 + (u64)i * 0x2b0;
        u32 *state = (u32 *)place;
        u8 **data = (u8 **)(place + 8);
        u64 *size = (u64 *)(place + 0x18);
        About *want = &v->list.file[i], *have = &v->loaded[i];
        if (v->old[i]) { hd_free(v->old[i]); v->old[i] = 0; }
        if (*data && ((kept && v->own) || !same(have, want))) {        /* the game lets go of it in the state after this one */
            v->old[i] = *data;
            *data = 0;
            *size = 0;
            *state = 0;
            *have = (About){0, {0, 0}};
        }
        if (!kept) continue;
        if (!*data && want->size) {
            u8 *buf = hd_malloc(want->size);
            path_to(path, "event_", (int)i);
            if (buf && read_all(path, buf, want->size)) { *data = buf; *size = want->size; *have = *want; }
            else if (buf) hd_free(buf);
        }
        *state = *data ? 1 : 3;                  /* 3: done, nothing there (delivered_data_from_files.c) */
        any |= *data != 0;
    }
    if (!kept) any = dl_has_data(0);
    v->own = !kept;
    before = v->shown;
    v->shown = any;
    return any | before;                         /* nothing any more: the game still has to let go of what it had */
}
