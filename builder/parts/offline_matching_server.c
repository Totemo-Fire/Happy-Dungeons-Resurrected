/* Offline matching server for Happy Dungeons PS4 v01.15: answers the game's libSceNpMatching2 calls (worlds, room
 * search, room creation, room data) inside the game, for the players at this console, with no PSN and no shadNet.
 *
 * Each console user has a context of their own (1 to 8), and the game lets each of them join the lobby the first one opened: with one number for all of them
 * the second one's join first took the first one out of the lobby, and then there was none to join.
 *
 * Built by build_patches.py (clang + ld.lld) into a flat blob placed in the eboot's free code space. It has no
 * writable data of its own: everything lives in one block from the game's malloc, whose pointer is kept at
 * hd_state + 0x70 (the unused tail of the data segment). All addresses are RIP-relative, so it works wherever the
 * eboot is loaded.
 *
 * Structure layouts and event codes follow shadPS4's libSceNpMatching2 (src/core/libraries/np/np_types2.h), which
 * Happy Dungeons v1.11 was verified against with a real shadNet server. Replies are delivered from
 * sceNpCheckCallback (m2_poll), after the request call has returned, as the real library does from its own thread.
 */
#include "matching_types.h"

#ifdef HD_HOST                                   /* the PC test build (online_client_on_a_pc.c) */
#define HID
#define API __declspec(dllexport)
#else
#define HID __attribute__((visibility("hidden")))
#define API __attribute__((used, visibility("hidden")))
#endif

extern u8 hd_state[] HID;
extern void *hd_malloc(u64 size) HID;
extern void hd_free(void *p) HID;
extern void us_me(s32 user, u64 *account, char *online_id) HID;   /* console_users_signed_in.c */

#ifndef ACCOUNT_ID
#define ACCOUNT_ID 0x4844000000000001ULL
#endif
#ifndef ONLINE_ID
#define ONLINE_ID "Player"
#endif

#define WORLDS 10
#define MAX_ATTR 8
#define ATTR_SIZE 512
#define QUEUE 32
#define SEATS 4

/* errors (shadPS4 np_error.h) */
#define ERR_INVALID_ARGUMENT 0x80550C0A
#define ERR_NO_SUCH_ROOM 0x80550D13
#define ERR_FORBIDDEN 0x80550D07
#define ERR_FULL 0x80550D19

/* events */
#define EV_CTX_STARTED 0x6F02
#define EV_CAUSE_CONTEXT_ACTION 11
#define EV_MEMBER_JOINED 0x8101
#define EV_MEMBER_LEFT 0x8102
#define EV_OWNER_CHANGED 0x1105

typedef struct { u16 id; u16 size; u64 tick; u8 data[ATTR_SIZE]; } Attr;

typedef struct {
    u8 used;            /* 1 context event, 2 request reply, 3 room event */
    u16 ctx, event;
    s32 err;
    u32 req;
    void *cb, *arg, *data;
    u64 room;
} Event;

/* a member of the lobby: one of the players at this console. ctx 0 = nobody */
typedef struct { u16 ctx, id; u8 team, group; u32 flags, nattr; u64 tick; Attr attr[MAX_ATTR]; } Seat;

typedef struct {
    volatile s32 lock;
    u32 next_req;
    u64 next_room;
    u64 tick;
    void *ctx_cb, *ctx_arg, *def_cb, *def_arg, *room_cb, *room_arg, *sig_cb, *sig_arg;
    s32 user[CONTEXTS];                          /* whose context 1, 2 ... is; 0 = free */
    Event q[QUEUE];
    u32 head, tail;
    /* the room we are in; only players at this console can be in it */
    u8 in_room, groups;
    u16 max_slot, next_id, owner;
    Seat seat[SEATS];
    u32 flags, world;
    u64 room, lobby;
    GroupConfig group[8];
    u32 nattr;
    Attr attr[MAX_ATTR];
    /* room-external attributes, as given at creation; returned by GetRoomDataExternalList */
    u32 nxint, nxsbin, nxbin;
    IntAttr xint[MAX_ATTR];
    Attr xsbin[MAX_ATTR], xbin[MAX_ATTR];
} G;
_Static_assert(__builtin_offsetof(G, user) == __builtin_offsetof(LobbyHead, user), "matching_types.h LobbyHead");

HID void *memset(void *d, int c, u64 n) { u8 *p = d; while (n--) *p++ = (u8)c; return d; }
HID void *memcpy(void *d, const void *s, u64 n) { u8 *p = d; const u8 *q = s; while (n--) *p++ = *q++; return d; }

static G *getg(void) {
    G **slot = (G **)(hd_state + 0x70);
    G *g = __atomic_load_n(slot, __ATOMIC_ACQUIRE);
    if (g) return g;
    G *n = hd_malloc(sizeof(G));
    if (!n) return 0;
    memset(n, 0, sizeof(G));
    n->next_req = 1;
    n->next_room = 1;
    n->tick = 63700000000000000ULL;     /* some time in 2019, in microseconds since year 1 */
    G *expected = 0;
    if (!__atomic_compare_exchange_n(slot, &expected, n, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        hd_free(n);
        return expected;
    }
    return n;
}

static void lock(G *g) { while (__atomic_exchange_n(&g->lock, 1, __ATOMIC_ACQUIRE)) __builtin_ia32_pause(); }
static void unlock(G *g) { __atomic_store_n(&g->lock, 0, __ATOMIC_RELEASE); }

/* with the lock held */
static __attribute__((noinline)) void put(G *g, u8 kind, u16 ctx, u16 event, s32 err, u32 req, void *cb, void *arg, void *data) {
    Event *e = &g->q[g->tail % QUEUE];
    if (e->used) {          /* full: drop (should not happen) */
        if (data) hd_free(data);
        return;
    }
    e->used = kind; e->room = g->room; e->ctx = ctx; e->event = event; e->err = err; e->req = req; e->cb = cb; e->arg = arg; e->data = data;
    g->tail++;
}
static void push(G *g, u8 kind, u16 ctx, u16 event, s32 err, u32 req, void *cb, void *arg, void *data) {
    lock(g);
    put(g, kind, ctx, event, err, req, cb, arg, data);
    unlock(g);
}

/* bump allocator for one reply */
typedef struct { u8 *base; u64 used, size; } Bump;
static void *take(Bump *b, u64 n) {
    u64 at = (b->used + 7) & ~7ULL;
    if (at + n > b->size) return 0;
    b->used = at + n;
    return b->base + at;
}
static int bump(Bump *b, u64 size) {
    b->base = hd_malloc(size);
    if (!b->base) return 0;
    memset(b->base, 0, size);
    b->used = 0; b->size = size;
    return 1;
}

/* ---- request plumbing ---- */

static s32 reply(u16 ctx, const ReqOpt *opt, u32 *req_id, u16 event, s32 err, void *data) {
    G *g = getg();
    if (!g) return ERR_INVALID_ARGUMENT;
    void *cb = g->def_cb, *arg = g->def_arg;
    if (opt && opt->cb) { cb = opt->cb; arg = opt->arg; }
    u32 id = __atomic_fetch_add(&g->next_req, 1, __ATOMIC_RELAXED);
    if (req_id) *req_id = id;
    push(g, 2, ctx, event, err, id, cb, arg, data);
    return 0;
}

/* the player whose context this is (console_users_signed_in.c: their account ID and console name) */
static u64 set_name(G *g, u16 ctx, OnlineId *o) {
    u64 account = 0;
    us_me(g->user[ctx - 1], &account, (char *)o);
    return account;
}
static __attribute__((noinline)) Seat *seat_of(G *g, u16 ctx, u16 id) {        /* by context, or by member number; ctx 0 and id 0: a free one */
    for (Seat *s = g->seat; s < g->seat + SEATS; s++)
        if (id ? s->ctx && s->id == id : s->ctx == ctx) return s;
    return 0;
}
static int known(u16 ctx) { return ctx && ctx <= CONTEXTS; }
static __attribute__((noinline)) u32 seated(G *g, int group) {                  /* how many, in one group or (0) all */
    u32 n = 0;
    for (Seat *s = g->seat; s < g->seat + SEATS; s++) n += s->ctx && (!group || s->group == group);
    return n;
}
static u64 seats_taken(G *g) {
    u64 mask = 0;
    for (int i = 0; i < SEATS; i++) mask |= (u64)(g->seat[i].ctx != 0) << i;
    return mask;
}
static u16 places_left(G *g) { u32 n = seated(g, 0); return g->max_slot > n ? (u16)(g->max_slot - n) : 0; }

static RoomGroup *build_groups(G *g, Bump *b) {
    if (!g->groups) return 0;
    RoomGroup *rg = take(b, sizeof(RoomGroup) * g->groups);
    if (!rg) return 0;
    for (int i = 0; i < g->groups; i++) {
        rg[i].id = (u8)(i + 1);
        rg[i].hasPasswd = g->group[i].hasPassword;
        rg[i].hasLabel = g->group[i].hasLabel;
        rg[i].label = g->group[i].label;
        rg[i].slots = g->group[i].slots;
        rg[i].groupMembers = seated(g, i + 1);
    }
    return rg;
}

static RoomDataInternal *build_room(G *g, Bump *b, RoomGroup *rg) {
    RoomDataInternal *r = take(b, sizeof *r);
    if (!r) return 0;
    r->maxSlot = g->max_slot;
    r->publicSlots = g->max_slot;
    r->openPublicSlots = places_left(g);
    r->serverId = 1;
    r->worldId = g->world;
    r->lobbyId = g->lobby;
    r->roomId = g->room;
    r->joinedSlotMask = seats_taken(g);
    r->flags = g->flags;
    r->roomGroup = rg;
    r->roomGroups = g->groups;
    if (g->nattr) {
        RoomBinAttrInternal *a = take(b, sizeof(RoomBinAttrInternal) * g->nattr);
        if (a) {
            for (u32 i = 0; i < g->nattr; i++) {
                u8 *d = take(b, g->attr[i].size ? g->attr[i].size : 1);
                if (d) memcpy(d, g->attr[i].data, g->attr[i].size);
                a[i].tick = g->attr[i].tick;
                a[i].memberId = g->owner;
                a[i].bin.id = g->attr[i].id;
                a[i].bin.data = g->attr[i].size ? d : 0;
                a[i].bin.size = g->attr[i].size;
            }
            r->internalBinAttr = a;
            r->internalBinAttrs = g->nattr;
        }
    }
    return r;
}

static MemberBinAttrInternal *build_member_bins(Seat *s, Bump *b) {
    if (!s->nattr) return 0;
    MemberBinAttrInternal *a = take(b, sizeof(MemberBinAttrInternal) * s->nattr);
    if (!a) return 0;
    for (u32 i = 0; i < s->nattr; i++) {
        u8 *d = take(b, s->attr[i].size ? s->attr[i].size : 1);
        if (d) memcpy(d, s->attr[i].data, s->attr[i].size);
        a[i].tick = s->attr[i].tick;
        a[i].bin.id = s->attr[i].id;
        a[i].bin.data = s->attr[i].size && d ? d : 0;
        a[i].bin.size = d ? s->attr[i].size : 0;
    }
    return a;
}

static __attribute__((noinline)) MemberA *build_member_a(G *g, Bump *b, RoomGroup *rg, Seat *s) {
    MemberA *m = take(b, sizeof *m);
    if (!m) return 0;
    m->joinTick = s->tick;
    m->user.accountId = set_name(g, s->ctx, &m->onlineId);
    m->user.platform = 3;           /* PS4 */
    m->memberId = s->id;
    m->teamId = s->team;
    m->natType = 2;
    m->flags = s->flags | (s->id == g->owner ? 0x80000000u : 0);
    m->roomGroup = (rg && s->group) ? &rg[s->group - 1] : 0;
    m->bin = build_member_bins(s, b);
    m->bins = m->bin ? s->nattr : 0;
    return m;
}

static void store_attrs(Attr *dst, u32 *n, const BinAttr *src, u64 count, u64 tick) {
    for (u64 i = 0; src && i < count; i++) {
        u32 j = 0;
        while (j < *n && dst[j].id != src[i].id) j++;
        if (j == *n) {
            if (*n == MAX_ATTR) continue;
            (*n)++;
        }
        u64 size = src[i].size > ATTR_SIZE ? ATTR_SIZE : src[i].size;
        dst[j].id = src[i].id;
        dst[j].size = (u16)size;
        dst[j].tick = tick;
        if (src[i].data) memcpy(dst[j].data, src[i].data, size);
    }
}

/* ---- members ---- */

static int bump_room(Bump *b) { return bump(b, 0x6000); }

/* the answer to opening or joining the lobby, as this context sees it */
static JoinResponseA *build_join(G *g, Bump *b, u16 ctx) {
    JoinResponseA *r = take(b, sizeof *r);
    RoomGroup *rg = build_groups(g, b);
    MemberA **at = &r->members;
    r->roomData = build_room(g, b, rg);
    for (Seat *s = g->seat; s < g->seat + SEATS; s++) {
        MemberA *m = s->ctx ? build_member_a(g, b, rg, s) : 0;
        if (!m) continue;
        *at = m;
        at = &m->next;
        r->membersNum++;
        if (s->ctx == ctx) r->me = m;
        if (s->id == g->owner) r->owner = m;
    }
    return r;
}
/* tells the others at this console that one joined or left */
static void tell_others(G *g, Seat *who, u16 event) {
    for (Seat *s = g->seat; s < g->seat + SEATS; s++) {
        struct { MemberA *member; u8 cause, pad[31]; } *u;
        Bump b;
        if (!s->ctx || s == who || !bump(&b, 0x3000)) continue;
        u = take(&b, sizeof *u);
        u->member = build_member_a(g, &b, build_groups(g, &b), who);
        u->cause = event == EV_MEMBER_LEFT;      /* 1: left by itself */
        put(g, 3, s->ctx, event, 0, 0, g->room_cb, g->room_arg, u);
    }
}
static void seat(G *g, Seat *s, u16 ctx, u8 team, const GroupLabel *label, const BinAttr *bin, u64 bins) {
    s->ctx = ctx;
    s->id = ++g->next_id;
    s->team = team;
    s->group = 0;
    s->flags = 0;
    s->nattr = 0;
    s->tick = g->tick;
    for (int i = 0; label && i < g->groups && !s->group; i++) {
        int same = g->group[i].hasLabel;
        for (int k = 0; k < 8; k++) same &= g->group[i].label.data[k] == label->data[k];
        if (same) s->group = (u8)(i + 1);
    }
    store_attrs(s->attr, &s->nattr, bin, bins, g->tick);
}
static __attribute__((noinline)) void unseat(G *g, u16 ctx) {
    Seat *s = ctx ? seat_of(g, ctx, 0) : 0;
    if (!g->in_room || !s) return;
    tell_others(g, s, EV_MEMBER_LEFT);
    u16 id = s->id, next = 0;
    s->ctx = 0;
    for (Seat *o = g->seat; o < g->seat + SEATS; o++)
        if (o->ctx && (!next || o->id < next)) next = o->id;
    if (!next) g->in_room = 0;
    if (!next || id != g->owner) return;
    g->owner = next;
    for (Seat *o = g->seat; o < g->seat + SEATS; o++) {
        u16 *u = o->ctx ? hd_malloc(40) : 0;
        if (!u) continue;
        memset(u, 0, 40);
        u[0] = id; u[1] = next;
        put(g, 3, o->ctx, EV_OWNER_CHANGED, 0, 0, g->room_cb, g->room_arg, u);
    }
}

/* ---- context ---- */

/* param: the user first. The same user always gets the same number while they have one. */
API s32 m2_create_ctx(const s32 *param, u16 *ctx) {
    G *g = getg();
    s32 user = param && *param ? *param : -1, at = -1;
    if (!g) return (s32)ERR_INVALID_ARGUMENT;
    lock(g);
    for (int i = CONTEXTS - 1; i >= 0; i--) if (!g->user[i]) at = i;
    for (int i = 0; i < CONTEXTS; i++) if (g->user[i] == user) at = i;
    if (at >= 0) g->user[at] = user;
    unlock(g);
    if (ctx) *ctx = (u16)(at + 1);
    return at < 0 ? (s32)ERR_INVALID_ARGUMENT : 0;
}
API s32 m2_destroy_ctx(u16 ctx) {
    G *g = getg();
    if (!g || !ctx || ctx > CONTEXTS) return 0;
    lock(g);
    unseat(g, ctx);
    g->user[ctx - 1] = 0;
    unlock(g);
    return 0;
}
API s32 m2_reg_ctx_cb(void *cb, void *arg) { G *g = getg(); if (g) { g->ctx_cb = cb; g->ctx_arg = arg; } return 0; }
API s32 m2_start(u16 ctx, u64 timeout) {
    (void)timeout;
    G *g = getg();
    if (g) push(g, 1, ctx, EV_CTX_STARTED, 0, 0, g->ctx_cb, g->ctx_arg, 0);
    return 0;
}
API s32 m2_default_opt(u16 ctx, const ReqOpt *opt) {
    (void)ctx;
    G *g = getg();
    if (g && opt) { g->def_cb = opt->cb; g->def_arg = opt->arg; }
    return 0;
}
API s32 m2_reg_room(u16 ctx, void *cb, void *arg) { (void)ctx; G *g = getg(); if (g) { g->room_cb = cb; g->room_arg = arg; } return 0; }
API s32 m2_reg_sig(u16 ctx, void *cb, void *arg) { (void)ctx; G *g = getg(); if (g) { g->sig_cb = cb; g->sig_arg = arg; } return 0; }
API s32 m2_server_id(u16 ctx, u16 *server) { (void)ctx; if (server) *server = 1; return 0; }

/* sceNpMatching2SignalingGetConnectionStatus(ctx, room, member, *status, *addr, *port): only players at this
 * console are in the room, and those need no connection, so every peer is "inactive". */
API s32 m2_conn_status(u16 ctx, u64 room, u16 member, s32 *status, u32 *addr, u16 *port) {
    (void)ctx; (void)room; (void)member;
    if (status) *status = 0;
    if (addr) *addr = 0;
    if (port) *port = 0;
    return 0;
}
API s32 m2_conn_info(void) { return (s32)ERR_INVALID_ARGUMENT; }

/* The game's network check (0x87b600, "Network Infomation Updating...") waits until sceNetCtlGetNatInfo reports the
 * STUN test as done (stunStatus != 0), then reads sceNpMatching2SignalingGetLocalNetInfo. Offline, the STUN test
 * never runs, so answer both: STUN done (2 = OK), NAT type 2, address 127.0.0.1. */
#define LOOPBACK 0x0100007Fu      /* 127.0.0.1 in network byte order */
typedef struct { u32 size; s32 stunStatus; s32 natType; u32 mappedAddr; } NatInfo;
typedef struct { u64 size; u32 localAddr; u32 mappedAddr; s32 natStatus; u8 pad[4]; } SignalingNetInfo;
API s32 m2_nat_info(NatInfo *info) {
    if (!info) return (s32)0x80412104;      /* SCE_NET_CTL_ERROR_INVALID_ADDR */
    info->stunStatus = 2;
    info->natType = 2;
    info->mappedAddr = LOOPBACK;
    return 0;
}
API s32 m2_local_net_info(SignalingNetInfo *info) {
    if (!info || info->size != sizeof *info) return (s32)ERR_INVALID_ARGUMENT;
    info->localAddr = LOOPBACK;
    info->mappedAddr = LOOPBACK;
    info->natStatus = 2;
    return 0;
}

/* ---- requests ---- */

API s32 m2_world_list(u16 ctx, const void *req, const ReqOpt *opt, u32 *id) {
    (void)req;
    Bump b;
    if (!bump(&b, sizeof(WorldListResponse) + sizeof(World) * WORLDS + 64)) return ERR_INVALID_ARGUMENT;
    WorldListResponse *r = take(&b, sizeof *r);
    World *w = take(&b, sizeof(World) * WORLDS);
    for (int i = 0; i < WORLDS; i++) {
        w[i].next = i + 1 < WORLDS ? &w[i + 1] : 0;
        w[i].worldId = (u32)(i + 1);
    }
    r->world = w;
    r->worldNum = WORLDS;
    return reply(ctx, opt, id, 0x0002, 0, r);
}

API s32 m2_search_room(u16 ctx, const SearchRequest *req, const ReqOpt *opt, u32 *id) {
    SearchResponse *r = hd_malloc(sizeof *r);
    if (!r) return ERR_INVALID_ARGUMENT;
    memset(r, 0, sizeof *r);
    r->range.start = req ? req->rangeStart : 1;          /* no rooms: the game then creates its own */
    return reply(ctx, opt, id, 0x7106, 0, r);
}

API s32 m2_create_join_room(u16 ctx, const CreateJoinRequestA *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    Bump b;
    if (!g || !req || !known(ctx) || !bump_room(&b)) return ERR_INVALID_ARGUMENT;
    lock(g);
    g->tick += 1000000;
    g->in_room = 1;
    g->room = g->next_room++;
    g->world = req->worldId;
    g->lobby = req->lobbyId;
    g->max_slot = req->maxSlot;
    g->flags = req->flags;
    g->groups = 0;
    for (u64 i = 0; req->groupConfig && i < req->groupConfigs && i < 8; i++) g->group[g->groups++] = req->groupConfig[i];
    g->nattr = 0;
    store_attrs(g->attr, &g->nattr, req->internalBinAttr, req->internalBinAttrs, g->tick);
    g->nxint = g->nxsbin = g->nxbin = 0;
    for (u64 i = 0; req->extSearchInt && i < req->extSearchInts && i < MAX_ATTR; i++) g->xint[g->nxint++] = req->extSearchInt[i];
    store_attrs(g->xsbin, &g->nxsbin, req->extSearchBin, req->extSearchBins, g->tick);
    store_attrs(g->xbin, &g->nxbin, req->extBin, req->extBins, g->tick);
    for (int i = 0; i < SEATS; i++) g->seat[i].ctx = 0;
    g->next_id = 0;
    g->owner = 1;
    seat(g, g->seat, ctx, req->teamId, req->joinGroupLabel, req->memberBin, req->memberBins);
    JoinResponseA *r = build_join(g, &b, ctx);
    unlock(g);
    return reply(ctx, opt, id, 0x7101, 0, r);
}

/* only the lobby of this console can be joined, by its other players */
API s32 m2_join_room(u16 ctx, const JoinRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    Bump b;
    s32 err = 0;
    if (!g || !req || !known(ctx) || !bump_room(&b)) return ERR_INVALID_ARGUMENT;
    lock(g);
    Seat *s = seat_of(g, 0, 0);
    if (!g->in_room || req->roomId != g->room) err = (s32)ERR_NO_SUCH_ROOM;
    else if (seat_of(g, ctx, 0)) err = (s32)ERR_FORBIDDEN;
    else if (!s || !places_left(g)) err = (s32)ERR_FULL;
    if (!err) {
        g->tick += 1000000;
        seat(g, s, ctx, req->teamId, req->label, req->bin, req->bins);
        build_join(g, &b, ctx);
        tell_others(g, s, EV_MEMBER_JOINED);
    }
    unlock(g);
    if (err) { hd_free(b.base); b.base = 0; }
    return reply(ctx, opt, id, 0x7102, err, b.base);
}

API s32 m2_leave_room(u16 ctx, const RoomIdRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    LeaveResponse *r = hd_malloc(sizeof *r);
    if (!g || !r) return ERR_INVALID_ARGUMENT;
    r->roomId = req ? req->roomId : g->room;
    lock(g);
    /* only our own words here: this copied the game's room lists for a diagnosis, and a list with an entry that was no longer valid ended the game
       */
    if (r->roomId == g->room) unseat(g, ctx);
    unlock(g);
    return reply(ctx, opt, id, 0x0103, 0, r);
}

/* GetRoomDataInternal: shadPS4 replies with a CreateJoinRoomResponse (room data first, then the member list). */
API s32 m2_get_room_internal(u16 ctx, const RoomIdRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    Bump b;
    if (!g) return ERR_INVALID_ARGUMENT;
    lock(g);
    if (!g->in_room || !known(ctx) || !seat_of(g, ctx, 0) || (req && req->roomId != g->room)) {      /* also one who has left while others stay */
        unlock(g);
        return reply(ctx, opt, id, 0x010A, (s32)ERR_NO_SUCH_ROOM, 0);
    }
    if (!bump_room(&b)) { unlock(g); return ERR_INVALID_ARGUMENT; }
    JoinResponse *r = take(&b, sizeof *r);
    Member **at = &r->members;
    r->roomData = build_room(g, &b, build_groups(g, &b));
    for (Seat *s = g->seat; s < g->seat + SEATS; s++) {
        Member *m = s->ctx ? take(&b, sizeof *m) : 0;
        if (!m) continue;
        m->joinDate = s->tick;
        set_name(g, s->ctx, &m->npId.handle);
        m->memberId = s->id;
        m->teamId = s->team;
        m->natType = 2;
        m->flags = s->flags | (s->id == g->owner ? 0x80000000u : 0);
        *at = m;
        at = &m->next;
        r->membersNum++;
        if (s->ctx == ctx) r->me = m;
        if (s->id == g->owner) r->owner = m;
    }
    unlock(g);
    return reply(ctx, opt, id, 0x010A, 0, r);
}

API s32 m2_get_member_internal(u16 ctx, const GetMemberInternalRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    Bump b;
    if (!g) return ERR_INVALID_ARGUMENT;
    lock(g);
    Seat *s = g->in_room && req && req->roomId == g->room && req->memberId ? seat_of(g, 0, req->memberId) : 0;
    if (!s) {
        unlock(g);
        return reply(ctx, opt, id, 0x710C, (s32)ERR_NO_SUCH_ROOM, 0);
    }
    if (!bump_room(&b)) { unlock(g); return ERR_INVALID_ARGUMENT; }
    MemberResponse *r = take(&b, sizeof *r);
    r->member = build_member_a(g, &b, build_groups(g, &b), s);
    unlock(g);
    return reply(ctx, opt, id, 0x710C, 0, r);
}

API s32 m2_set_room_internal(u16 ctx, const SetRoomInternalRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    if (!g) return ERR_INVALID_ARGUMENT;
    lock(g);
    if (req && g->in_room && req->roomId == g->room) {
        g->tick += 1000;
        g->flags = (g->flags & ~req->flagFilter) | (req->flagAttr & req->flagFilter);
        store_attrs(g->attr, &g->nattr, req->bin, req->bins, g->tick);
    }
    unlock(g);
    return reply(ctx, opt, id, 0x0109, 0, 0);
}

API s32 m2_set_member_internal(u16 ctx, const SetMemberInternalRequest *req, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    if (!g) return ERR_INVALID_ARGUMENT;
    lock(g);
    Seat *s = req && known(ctx) && g->in_room && req->roomId == g->room ? seat_of(g, ctx, 0) : 0;
    if (s) {
        g->tick += 1000;
        if (req->teamId) s->team = req->teamId;
        s->flags = (s->flags & ~req->flagFilter) | (req->flagAttr & req->flagFilter);
        store_attrs(s->attr, &s->nattr, req->bin, req->bins, g->tick);
    }
    unlock(g);
    return reply(ctx, opt, id, 0x010B, 0, 0);
}

/* lists that are empty offline: other rooms, other members, other users */
static s32 empty_list(u16 ctx, const ReqOpt *opt, u32 *id, u16 event) {
    ListResponse *r = hd_malloc(sizeof *r);
    if (!r) return ERR_INVALID_ARGUMENT;
    r->list = 0;
    r->num = 0;
    return reply(ctx, opt, id, event, 0, r);
}
/* attribute ids the request asks for (none listed: all) */
static int wanted(const ExtListRequest *q, u16 id) {
    if (!q || !q->attrId || !q->attrIds) return 1;
    for (u64 i = 0; i < q->attrIds; i++) if (q->attrId[i] == id) return 1;
    return 0;
}
static BinAttr *ext_bins(Bump *b, const ExtListRequest *q, const Attr *src, u32 n, u64 *count) {
    BinAttr *a = take(b, sizeof(BinAttr) * (n ? n : 1));
    *count = 0;
    if (!a) return 0;
    for (u32 i = 0; i < n; i++) {
        if (!wanted(q, src[i].id)) continue;
        u8 *d = take(b, src[i].size ? src[i].size : 1);
        if (d) memcpy(d, src[i].data, src[i].size);
        a[*count].id = src[i].id;
        a[*count].data = src[i].size ? d : 0;
        a[*count].size = src[i].size;
        (*count)++;
    }
    return *count ? a : 0;
}

/* GetRoomDataExternalList (A): the public data of the rooms asked for. Only our own room exists offline;
   the game asks for it right after creating it, and leaves the room when the list comes back empty. */
API s32 m2_room_ext_list(u16 ctx, const ExtListRequest *q, const ReqOpt *opt, u32 *id) {
    G *g = getg();
    if (!g) return ERR_INVALID_ARGUMENT;
    Bump b;
    if (!bump(&b, 0x3000)) return ERR_INVALID_ARGUMENT;
    lock(g);
    ExtListResponseA *r = take(&b, sizeof *r);
    RoomExtA *prev = 0;
    for (u64 k = 0; g->in_room && q && q->roomId && k < q->roomIds; k++) {
        if (q->roomId[k] != g->room) continue;
        RoomExtA *e = take(&b, sizeof *e);
        if (!e) break;
        e->maxSlot = g->max_slot;
        e->curMembers = (u16)seated(g, 0);
        e->flags = g->flags;
        e->serverId = 1;
        e->worldId = g->world;
        e->lobbyId = g->lobby;
        e->roomId = g->room;
        e->joinedSlotMask = seats_taken(g);
        e->publicSlots = g->max_slot;
        e->openPublicSlots = places_left(g);
        e->owner.accountId = set_name(g, seat_of(g, 0, g->owner)->ctx, &e->ownerOnlineId);
        e->owner.platform = 3;          /* PS4 */
        if (g->groups) {
            RoomGroupInfo *gi = take(&b, sizeof(RoomGroupInfo) * g->groups);
            if (gi) {
                for (int i = 0; i < g->groups; i++) {
                    gi[i].id = (u8)(i + 1);
                    gi[i].hasPasswd = g->group[i].hasPassword;
                    gi[i].slots = g->group[i].slots;
                    gi[i].groupMembers = seated(g, i + 1);
                }
                e->roomGroup = gi;
                e->roomGroups = g->groups;
            }
        }
        IntAttr *ia = take(&b, sizeof(IntAttr) * (g->nxint ? g->nxint : 1));
        for (u32 i = 0; ia && i < g->nxint; i++)
            if (wanted(q, g->xint[i].id)) ia[e->extSearchInts++] = g->xint[i];
        e->extSearchInt = e->extSearchInts ? ia : 0;
        e->extSearchBin = ext_bins(&b, q, g->xsbin, g->nxsbin, &e->extSearchBins);
        e->extBin = ext_bins(&b, q, g->xbin, g->nxbin, &e->extBins);
        if (prev) prev->next = e; else r->room = e;
        prev = e;
        r->rooms++;
    }
    unlock(g);
    return reply(ctx, opt, id, 0x7005, 0, r);
}
API s32 m2_member_ext_list(u16 c, const void *q, const ReqOpt *o, u32 *i) { (void)q; return empty_list(c, o, i, 0x7003); }
API s32 m2_user_info_list(u16 c, const void *q, const ReqOpt *o, u32 *i) { (void)q; return empty_list(c, o, i, 0x7008); }

/* requests whose reply carries no data */
#define NODATA(name, ev) \
    API s32 name(u16 c, const void *q, const ReqOpt *o, u32 *i) { (void)q; return reply(c, o, i, ev, 0, 0); }
NODATA(m2_set_room_external, 0x0004)
NODATA(m2_set_user_info, 0x0007)
NODATA(m2_grant_owner, 0x0104)
NODATA(m2_kickout, 0x0105)
NODATA(m2_room_chat, 0x0107)
NODATA(m2_room_message, 0x0108)
NODATA(m2_set_signaling_opt, 0x010D)
NODATA(m2_join_lobby, 0x0201)
NODATA(m2_leave_lobby, 0x0202)
NODATA(m2_lobby_chat, 0x0203)
NODATA(m2_set_lobby_member, 0x0205)
NODATA(m2_lobby_info_list, 0x0006)
NODATA(m2_lobby_member, 0x7206)
NODATA(m2_lobby_member_list, 0x7207)

/* ---- delivery: called from sceNpCheckCallback ---- */

API void m2_poll(void) {
    G **slot = (G **)(hd_state + 0x70);
    G *g = __atomic_load_n(slot, __ATOMIC_ACQUIRE);
    if (!g) return;
    for (int n = 0; n < QUEUE; n++) {
        lock(g);
        Event *e = &g->q[g->head % QUEUE];
        if (!e->used) { unlock(g); return; }
        Event ev = *e;
        e->used = 0;
        g->head++;
        unlock(g);
        if (ev.used == 1) {
            if (ev.cb) ((ctx_cb_t)ev.cb)(ev.ctx, ev.event, EV_CAUSE_CONTEXT_ACTION, ev.err, ev.arg);
        } else if (ev.used == 3) {
            if (ev.cb) ((room_cb_t)ev.cb)(ev.ctx, ev.room, ev.event, ev.data, ev.arg);
        } else if (ev.cb) {
            ((req_cb_t)ev.cb)(ev.ctx, ev.req, ev.event, ev.err, ev.data, ev.arg);
        }
        if (ev.data) hd_free(ev.data);
    }
}
