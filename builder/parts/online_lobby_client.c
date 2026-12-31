/* Online lobby for Happy Dungeons PS4 v01.15: passes the game's libSceNpMatching2 calls to our server
 * (server/, PROTOCOL.md) while it is connected. Otherwise they fail, and the game says that there is a network
 * error; with the part "solo" they go to the offline lobby (offline_matching_server.c) instead.
 *
 * Only in the online edition (build_patches.py --online). For a PS4 the server's address and the player's account key are in the config block at
 * mo_config, a patch line of its own (part "online"); for shadPS4 that block is empty but for its first words, and both come from shadPS4's login
 * (sign_in_with_shadps4.c). Without the line everything here hands over to the offline functions.
 *
 * A thread of our own does all the network work: signing in (challenge and answer, the key is never sent), reading
 * the server's messages, and looking for a path to each other player through the game's own P2P port (second socket,
 * virtual port 29001). The game gets its answers from sceNpCheckCallback (mo_poll), as from the offline lobby.
 * Rooms of the server have numbers from ONLINE_ROOM up, the offline lobby's are small: every call about a room goes
 * where the room is, so losing or getting the connection never mixes the two.
 *
 * Several players at this console: each has a context of their own (offline_matching_server.c hands them out) and a place of their own in the
 * lobby. Every request, answer and event carries its context. Paths lead to other consoles, not to members; the server says who sits where (LINK).
 *
 * Nothing the server sends is trusted: replies are blocks with offsets (layouts.py), checked against SHAPES before
 * they become the game's structures. Structures lie in order and never overlap, so none can be changed after it was
 * checked. No writable data here; the state is one block from the game's malloc, pointer at hd_state + 0x78.
 */
#include "online_config.h"


#define PROTOCOL 4
#define ONLINE_ROOM (1ULL << 32)
#define MAX_FRAME 16384
#define PENDING 16
#define PEERS 3
#define PLACES 3
#define LINKS 4                                  /* members of a lobby */
#define VPORT 29001
#define P2P_PORT 3658
#define DONTWAIT 0x80
#define ERR_INVALID_ARGUMENT 0x80550C0A
#define ERR_NO_SUCH_ROOM 0x80550D13
#define ERR_SERVER 0x80550D01
#define ERR_LOST 0x80550C1F

enum { HELLO = 1, CHALLENGE, PROOF, WELCOME, REFUSED, REQUEST, REPLY, ROOM_EVENT, PEER, PROBE_OK, PATH, PING, PONG, INVITE, CODE, ASK_JEWELS, JEWELS_ARE, LINK, DATA = 25 };
enum { R_SEARCH = 0x7106, R_CREATE = 0x7101, R_JOIN = 0x7102, R_LEAVE = 0x0103, R_EXT_LIST = 0x7005,
       R_SET_EXTERNAL = 0x0004, R_SET_INTERNAL = 0x0109, R_GET_INTERNAL = 0x010A };
enum { E_JOINED = 0x8101, E_LEFT = 0x8102, E_KICKED = 0x1103, E_DESTROYED = 0x1104, E_OWNER = 0x1105, E_ROOM_DATA = 0x1106 };
enum { S_DEAD = 0x5101, S_ESTABLISHED = 0x5102 };


typedef struct { u8 len, family; u16 port; u32 addr; u16 vport; u8 zero[6]; } Addr;
typedef struct { u64 sec, nsec; } Time;

extern u8 hd_state[] HID;
extern const u32 sha_h[8] HID, sha_k[64] HID;    /* the game's own SHA-256 tables */
extern void *hd_malloc(u64 size) HID;
extern void hd_free(void *p) HID;
extern s32 p_socket(s32 domain, s32 type, s32 proto) HID;
extern s32 p_connect(s32 fd, const void *addr, u32 len) HID;
extern s32 p_bind(s32 fd, const void *addr, u32 len) HID;
extern s32 p_setsockopt(s32 fd, s32 level, s32 name, const void *val, u32 len) HID;
extern s32 p_getsockname(s32 fd, void *addr, u32 *len) HID;
extern s64 p_send(s32 fd, const void *buf, u64 n, s32 flags) HID;
extern s64 p_recv(s32 fd, void *buf, u64 n, s32 flags) HID;
extern s64 p_sendto(s32 fd, const void *buf, u64 n, s32 flags, const void *addr, u32 len) HID;
extern s64 p_recvfrom(s32 fd, void *buf, u64 n, s32 flags, void *addr, u32 *len) HID;
extern s32 p_close(s32 fd) HID;
extern s32 *p_errno(void) HID;
extern s32 u_initial(s32 *user) HID;
extern s32 ma_online_id(s32 user, char *out) HID;                 /* online_account.c */
extern s32 clk_gettime(s32 id, Time *t) HID;
extern s32 k_usleep(u32 us) HID;
extern s32 k_thread(void **thread, const void *attr, void *(*start)(void *), void *arg, const char *name) HID;

extern int fs_find(u32 *ip, u16 *port) HID;                       /* find_server_by_name.c */
extern u64 sp_who(char *name) HID;                                /* sign_in_with_shadps4.c */
extern int sv_data(Link *l, u32 req, const u8 *b, u32 n) HID;     /* saves_kept_by_server.c */
extern int sp_key(u8 key[32], u32 *ip, u16 *port) HID;
extern void m2_poll(void) HID;                                    /* offline_matching_server.c */
extern s32 m2_search_room(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_destroy_ctx(u16) HID;
extern s32 m2_create_join_room(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_join_room(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_leave_room(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_room_ext_list(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_set_room_external(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_set_room_internal(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_get_room_internal(u16, const void *, const ReqOpt *, u32 *) HID;
extern s32 m2_conn_status(u16, u64, u16, s32 *, u32 *, u16 *) HID;
extern s32 m2_conn_info(void) HID;

/* one thing to tell the game from mo_poll */
typedef struct Node {
    struct Node *next;
    u8 kind;                                     /* 1 request answered, 2 room event, 3 path event */
    u16 event, member, ctx;
    s32 err;
    u32 req;
    u64 room;
    void *cb, *arg;
    u64 has_data;
    u8 data[];
} Node;

typedef struct { u32 id; u16 event, ctx; u64 room; void *cb, *arg; } Pending;
typedef struct { u32 ip; u16 port; u16 zero; } Place;             /* network order */
enum { P_FREE, P_LOOK, P_HELLO, P_ACTIVE };
typedef struct { u8 state, relay, told; u8 places; u16 console; u8 token[8]; Place place[PLACES], at; u32 next; } Peer;
typedef struct { u16 member, console, ctxs; } Way;               /* a member at another console, and which of our contexts reach them (bits) */

typedef struct {
    LINK_FIELDS                                  /* online_config.h; must be first */
    volatile s32 lock;
    s32 tcp, udp;                                /* descriptor + 1, 0 = none */
    u32 next_req, heard, pinged, hello, hello_ok, connects, bad;
    Node *head, *tail;
    Pending pend[PENDING];
    u32 ip;                                      /* the server's number and port (network order): from the patch or from find_server_by_name.c */
    u16 port;
    u64 room;                                    /* the online room we are in, 0 = none */
    u32 seats;                                   /* our contexts in it (bits) */
    Peer peer[PEERS];
    Way way[LINKS];
    u64 base;                                    /* who signs in, and with which key: from the patch, or shadPS4's login */
    u8 key[32];
    u8 nonce[16], challenge[16], token[16];
    Place me;                                    /* where our own P2P port is seen from outside: told by the server with every answer to a hello */
    u64 invite;
    char invite_from[17], code[9];
    u32 rxn;
    u8 rx[MAX_FRAME];
    u8 tx[MAX_FRAME];                            /* a whole message, so that it leaves in one piece; behind the lock */
} O;

HID void *memset(void *d, int c, u64 n);         /* offline_matching_server.c */
HID void *memcpy(void *d, const void *s, u64 n);

static int same(const void *a, const void *b, u32 n) {
    const u8 *p = a, *q = b;
    u8 diff = 0;
    while (n--) diff |= *p++ ^ *q++;
    return !diff;
}
static O *geto(void) { return *(O *volatile *)(hd_state + 0x78); }
static LobbyHead *head(void) { return *(LobbyHead *volatile *)(hd_state + 0x70); }
static void lock(O *o) { while (__atomic_exchange_n(&o->lock, 1, __ATOMIC_ACQUIRE)) __builtin_ia32_pause(); }
static void unlock(O *o) { __atomic_store_n(&o->lock, 0, __ATOMIC_RELEASE); }
static int lobby_started(void) { LobbyHead *h = head(); return h && h->ctx_cb; }
static int online(O *o) { return o && o->phase == 2; }
static u32 now_ms(void) {
    Time t = {0, 0};
    clk_gettime(4, &t);                          /* CLOCK_MONOTONIC */
    return (u32)(t.sec * 1000 + t.nsec / 1000000);
}
static u32 bit(u16 ctx) { return ctx && ctx <= CONTEXTS ? 1u << ctx : 0; }
static u16 be16(u16 v) { return (u16)(v >> 8 | v << 8); }

/* ---- SHA-256, messages up to 119 bytes ---- */

static u32 be32(u32 v) { return __builtin_bswap32(v); }
static u32 ror(u32 v, int n) { return v >> n | v << (32 - n); }
static void sha256(const void *msg, u32 n, u8 out[32]) {
    u32 h[8], w[64], v[8];
    u8 b[128];
    u32 blocks = n < 56 ? 1 : 2;
    memset(b, 0, sizeof b);
    memcpy(b, msg, n);
    b[n] = 0x80;
    u32 bits = be32(n * 8);
    memcpy(b + blocks * 64 - 4, &bits, 4);
    memcpy(h, sha_h, 32);
    for (u32 k = 0; k < blocks; k++) {
        memcpy(w, b + 64 * k, 64);
        for (int i = 0; i < 16; i++) w[i] = be32(w[i]);
        for (int i = 16; i < 64; i++)
            w[i] = w[i - 16] + w[i - 7] + (ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ w[i - 15] >> 3)
                 + (ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ w[i - 2] >> 10);
        memcpy(v, h, 32);
        for (int i = 0; i < 64; i++) {
            u32 t1 = v[7] + (ror(v[4], 6) ^ ror(v[4], 11) ^ ror(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) + sha_k[i] + w[i];
            u32 t2 = (ror(v[0], 2) ^ ror(v[0], 13) ^ ror(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
            for (int j = 7; j > 0; j--) v[j] = v[j - 1];
            v[4] += t1;
            v[0] = t1 + t2;
        }
        for (int i = 0; i < 8; i++) h[i] += v[i];
    }
    for (int i = 0; i < 8; i++) h[i] = be32(h[i]);
    memcpy(out, h, 32);
}
static void proof(O *o, const char *label, u8 out[32]) {
    struct __attribute__((packed)) { u8 key[32]; char label[6]; u8 c[16], s[16]; u64 base, version; } m;
    memcpy(m.key, o->key, 32);
    memcpy(m.label, label, 6);
    memcpy(m.c, o->nonce, 16);
    memcpy(m.s, o->challenge, 16);
    m.base = o->base;
    m.version = mo_config.version;
    sha256(&m, sizeof m, out);
}

/* ---- checking the server's blocks ---- */

#define ATTR_MAX 45      /* the game copies room attribute 0x57 (45 bytes when it sends it) into 48 bytes of its stack,
                            by the size in the block (0x8cc4f0): never let more through */

/* field kinds: pointer that may be null / must be set, array (count behind the pointer), bytes (size behind it),
   list (count at `count`, next element's pointer first in each), must be 0 (made so), end of a name (made so) */
enum { K_PTR = 1, K_REQ, K_ARR, K_DATA, K_LIST, K_ZERO, K_TERM };
enum { T_NONE, T_JOIN_A, T_JOIN, T_SEARCH, T_EXT_LIST, T_LEAVE, T_MEMBER_UPDATE, T_OWNER_UPDATE, T_ROOM_UPDATE,
       T_ROOM_DATA_UPDATE, T_ROOM, T_GROUP, T_ROOM_BIN, T_ROOM_BIN_PTR, T_MEMBER_BIN, T_GROUP_INFO, T_INT, T_BIN,
       T_FLAGS, T_MEMBER_A, T_MEMBER, T_ROOM_EXT };       /* the last three begin with a next pointer */
#define T_NEXT T_MEMBER_A
static const u8 SIZES[] = {0, 40, 40, 24, 16, 8, 40, 40, 32, 72, 88, 20, 40, 8, 32, 12, 8, 24, 8, 88, 88, 168};
typedef struct { u8 of, kind, at, type, count; } Field;
static const Field SHAPES[] = {
    {T_JOIN_A, K_REQ, 0, T_ROOM, 0}, {T_JOIN_A, K_LIST, 8, T_MEMBER_A, 16}, {T_JOIN_A, K_REQ, 24, T_MEMBER_A, 0},
    {T_JOIN_A, K_REQ, 32, T_MEMBER_A, 0},
    {T_JOIN, K_REQ, 0, T_ROOM, 0}, {T_JOIN, K_LIST, 8, T_MEMBER, 16}, {T_JOIN, K_REQ, 24, T_MEMBER, 0},
    {T_JOIN, K_REQ, 32, T_MEMBER, 0},
    {T_SEARCH, K_LIST, 16, T_ROOM_EXT, 8}, {T_EXT_LIST, K_LIST, 0, T_ROOM_EXT, 8},
    {T_MEMBER_UPDATE, K_REQ, 0, T_MEMBER_A, 0}, {T_MEMBER_UPDATE, K_ZERO, 32, 0, 0},
    {T_OWNER_UPDATE, K_ZERO, 8, 0, 0}, {T_OWNER_UPDATE, K_ZERO, 32, 0, 0},
    {T_ROOM_UPDATE, K_ZERO, 24, 0, 0},
    {T_ROOM_DATA_UPDATE, K_REQ, 0, T_ROOM, 0}, {T_ROOM_DATA_UPDATE, K_PTR, 8, T_FLAGS, 0},
    {T_ROOM_DATA_UPDATE, K_PTR, 16, T_FLAGS, 0}, {T_ROOM_DATA_UPDATE, K_ZERO, 24, 0, 0},
    {T_ROOM_DATA_UPDATE, K_ZERO, 32, 0, 0}, {T_ROOM_DATA_UPDATE, K_ZERO, 40, 0, 0},
    {T_ROOM_DATA_UPDATE, K_ZERO, 48, 0, 0}, {T_ROOM_DATA_UPDATE, K_ARR, 56, T_ROOM_BIN_PTR, 0},
    {T_ROOM, K_ARR, 0x30, T_GROUP, 0}, {T_ROOM, K_ARR, 0x48, T_ROOM_BIN, 0},
    {T_ROOM_BIN, K_DATA, 24, 0, 0}, {T_ROOM_BIN_PTR, K_REQ, 0, T_ROOM_BIN, 0}, {T_MEMBER_BIN, K_DATA, 16, 0, 0},
    {T_BIN, K_DATA, 8, 0, 0},
    {T_MEMBER_A, K_TERM, 48, 0, 0}, {T_MEMBER_A, K_PTR, 0x40, T_GROUP, 0}, {T_MEMBER_A, K_ARR, 0x48, T_MEMBER_BIN, 0},
    {T_MEMBER, K_TERM, 32, 0, 0}, {T_MEMBER, K_PTR, 0x40, T_GROUP, 0}, {T_MEMBER, K_ARR, 0x48, T_MEMBER_BIN, 0},
    {T_ROOM_EXT, K_TERM, 96, 0, 0}, {T_ROOM_EXT, K_ARR, 104, T_GROUP_INFO, 0}, {T_ROOM_EXT, K_ARR, 120, T_INT, 0},
    {T_ROOM_EXT, K_ARR, 136, T_BIN, 0}, {T_ROOM_EXT, K_ARR, 152, T_BIN, 0},
};
_Static_assert(sizeof(RoomDataInternal) == 88 && sizeof(MemberA) == 88 && sizeof(Member) == 88 && sizeof(RoomExtA) == 168
               && sizeof(RoomGroup) == 20 && sizeof(RoomBinAttrInternal) == 40 && sizeof(MemberBinAttrInternal) == 32
               && sizeof(BinAttr) == 24 && sizeof(JoinResponseA) == 40 && sizeof(SearchResponse) == 24, "SIZES");
_Static_assert(__builtin_offsetof(MemberA, onlineId.term) == 48 && __builtin_offsetof(Member, npId.handle.term) == 32
               && __builtin_offsetof(RoomExtA, ownerOnlineId.term) == 96, "K_TERM");

typedef struct { u8 *b; u64 used, size; } Block;

/* the object at offset *p, `n` bytes: must begin after everything taken so far. Turns the offset into a pointer. */
static u8 *claim(Block *k, u64 *p, u64 n) {
    u64 at = *p;
    if ((at & 7) || at < k->used || at > k->size || n > k->size - at) return 0;
    k->used = at + n;
    *p = (u64)(k->b + at);
    return k->b + at;
}

static int check(Block *k, u8 *s, int type) {
    for (u32 i = 0; i < sizeof SHAPES / sizeof *SHAPES; i++) {
        const Field *f = &SHAPES[i];
        if (f->of != type) continue;
        u64 *p = (u64 *)(s + f->at);
        u32 size = SIZES[f->type];
        u8 *t;
        switch (f->kind) {
        case K_ZERO: *p = 0; break;
        case K_TERM: *(u32 *)p = 0; break;
        case K_REQ:
        case K_PTR:
            if (!*p) {
                if (f->kind == K_REQ) return 0;
                break;
            }
            if (!(t = claim(k, p, size)) || !check(k, t, f->type)) return 0;
            if (f->type >= T_NEXT) *(u64 *)t = 0;
            break;
        case K_ARR:
        case K_DATA:
            if (!p[1]) { *p = 0; break; }
            if (p[1] > (f->kind == K_ARR ? 64 : ATTR_MAX)) return 0;
            if (f->kind == K_DATA) size = 1;
            if (!(t = claim(k, p, p[1] * size))) return 0;
            if (f->kind == K_ARR)
                for (u64 j = 0; j < p[1]; j++)
                    if (!check(k, t + j * size, f->type)) return 0;
            break;
        case K_LIST: {
            u64 n = 0;
            while (*p) {
                if (!(t = claim(k, p, size)) || !check(k, t, f->type)) return 0;
                p = (u64 *)t;
                n++;
            }
            if (n != *(u64 *)(s + f->count)) return 0;
        }
        }
    }
    return 1;
}
static int check_block(u8 *b, u64 size, int type) {
    Block k = {b, SIZES[type], size};
    return size >= SIZES[type] && check(&k, b, type);
}

#ifdef HD_HOST
API int h_check(u8 *b, u64 size, int type) { return check_block(b, size, type); }
#endif

/* ---- telling the game ---- */

static __attribute__((noinline)) void push(O *o, u8 kind, u16 ctx, u16 event, s32 err, u32 req, u64 room, u16 member, const Pending *p, const void *data, u64 n) {
    Node *e = hd_malloc(sizeof(Node) + n + 8);
    if (!e) return;
    memset(e, 0, sizeof *e);
    e->kind = kind; e->event = event; e->err = err; e->req = req; e->room = room; e->member = member; e->ctx = ctx;
    if (p) { e->cb = p->cb; e->arg = p->arg; }
    if (data) { memcpy(e->data, data, n); e->has_data = 1; }
    lock(o);
    if (o->tail) o->tail->next = e; else o->head = e;
    o->tail = e;
    unlock(o);
}
/* the same with a block of the server's; 0 = the block is broken */
static void left_room(O *o) {
    o->room = 0;
    o->seats = 0;
    o->code[0] = 0;
    memset(o->peer, 0, sizeof o->peer);
    memset(o->way, 0, sizeof o->way);
}
static int push_block(O *o, u8 kind, u16 ctx, u16 event, u32 req, u64 room, const Pending *p, const u8 *data, u64 n, int type) {
    Node *e = hd_malloc(sizeof(Node) + n + 8);
    if (!e) return 0;
    memset(e, 0, sizeof *e);
    memcpy(e->data, data, n);
    if (!check_block(e->data, n, type)) { hd_free(e); return 0; }
    e->kind = kind; e->event = event; e->req = req; e->room = room; e->has_data = 1; e->ctx = ctx;
    if (p) { e->cb = p->cb; e->arg = p->arg; }
    if (type == T_JOIN_A) {
        u64 new = ((JoinResponseA *)e->data)->roomData->roomId;
        if (new != o->room) left_room(o);        /* a further player of ours joins the same one */
        o->room = new;
        o->seats |= bit(ctx);
    }
    lock(o);
    if (o->tail) o->tail->next = e; else o->head = e;
    o->tail = e;
    unlock(o);
    return 1;
}

/* a request that failed. Leaving always works: the room is gone for us either way. */
static void fail(O *o, const Pending *p, s32 err) {
    if (p->event == R_LEAVE) push(o, 1, p->ctx, p->event, 0, p->id, 0, 0, p, &p->room, 8);
    else push(o, 1, p->ctx, p->event, err, p->id, 0, 0, p, 0, 0);
}

/* this player of ours is out of the lobby; with the last one it is over for the console */
static void stand_up(O *o, u16 ctx) {
    o->seats &= ~bit(ctx);
    for (Way *w = o->way; w < o->way + LINKS; w++) w->ctxs &= (u16)~bit(ctx);
    if (!o->seats) left_room(o);
}

/* ---- sending ---- */

typedef struct { u8 *p; u32 n; } Out;
static __attribute__((noinline)) void put(Out *w, const void *data, u32 n) {
    if (w->n + n <= MAX_FRAME) memcpy(w->p + w->n, data, n);
    w->n += n;                                   /* over the end: refused in send_frame */
}
static __attribute__((noinline)) void put_u8(Out *w, u8 v) { put(w, &v, 1); }
static __attribute__((noinline)) void put_u16(Out *w, u16 v) { put(w, &v, 2); }
static __attribute__((noinline)) void put_u32(Out *w, u32 v) { put(w, &v, 4); }
static __attribute__((noinline)) void put_u64(Out *w, u64 v) { put(w, &v, 8); }

static int send_frame(O *o, u16 type, u32 req, const void *body, u32 n) {
    lock(o);
    u32 *h = (u32 *)o->tx;                       /* n: at most PIECE and a few words more */
    h[0] = 12 + n; h[1] = type; h[2] = req;
    memcpy(h + 3, body, n);
    int ok = o->tcp && p_send(o->tcp - 1, h, 12 + n, 0) == 12 + (s64)n;
    unlock(o);
    return ok;
}

/* ---- paths to the other players (UDP) ---- */

static void set_addr(Addr *a, u32 ip, u16 port, u16 vport) {
    memset(a, 0, sizeof *a);
    a->len = 16; a->family = 2; a->port = port; a->addr = ip; a->vport = be16(vport);
}
static void udp_send(O *o, u32 ip, u16 port, u8 kind, const u8 *data, u32 n, int flag) {
    u8 b[24] = {'H', 'D', 'O', 'U', kind};
    Addr to;
    memcpy(b + 5, data, n);
    n += 5;
    if (flag >= 0) b[n++] = (u8)flag;
    set_addr(&to, ip, port, VPORT);
    p_sendto(o->udp - 1, b, n, 0, &to, 16);
}
static void udp_open(O *o) {
    Addr me;
    s32 one = 1, fd = p_socket(2, 6, 0);         /* SOCK_DGRAM_P2P */
    if (fd < 0) return;
    p_setsockopt(fd, 0xffff, 4, &one, 4);        /* SO_REUSEADDR, as the game sets on its own */
    set_addr(&me, 0, be16(P2P_PORT), VPORT);
    if (p_bind(fd, &me, 16) < 0) { p_close(fd); return; }
    o->udp = fd + 1;
}
static void udp_step(O *o, u32 now) {
    u8 b[64];
    if (!o->udp) return;
    for (int k = 0; k < 32; k++) {
        Addr from;
        u32 len = sizeof from;
        s64 n = p_recvfrom(o->udp - 1, b, sizeof b, DONTWAIT, &from, &len);
        if (n <= 0) break;
        if (n < 5 || !same(b, "HDOU", 4)) continue;
        if (b[4] == 2 && from.addr == o->ip && from.port == o->port) {
            o->hello_ok = 1;
            if (n == 11) memcpy(&o->me, b + 5, 6);
        }
        if (b[4] != 3 || n != 14) continue;
        for (Peer *p = o->peer; p < o->peer + PEERS; p++) {
            if (!p->state || !same(p->token, b + 5, 8)) continue;
            if (!b[13]) udp_send(o, from.addr, from.port, 3, p->token, 8, 1);
            else if (p->state == P_LOOK && !p->told) {
                struct { u64 room; u16 console; u32 ip; u16 port; } __attribute__((packed)) m = {o->room, p->console, from.addr, from.port};
                p->told = 1;
                send_frame(o, PROBE_OK, 0, &m, sizeof m);
            }
        }
    }
    if ((s32)(now - o->hello) >= 0) {            /* once a second until answered, then often enough for a router */
        udp_send(o, o->ip, o->port, 1, o->token, 16, -1);
        o->hello = now + (o->hello_ok ? 15000 : 1000);
        o->hello_ok = 0;
    }
    for (Peer *p = o->peer; p < o->peer + PEERS; p++) {
        if (!p->state || (s32)(now - p->next) < 0) continue;
        p->next = now + (p->state == P_ACTIVE ? 5000 : 200);
        if (p->state == P_LOOK)
            for (int i = 0; i < p->places; i++) udp_send(o, p->place[i].ip, p->place[i].port, 3, p->token, 8, 0);
        else if (p->relay) udp_send(o, p->at.ip, p->at.port, 1, o->token, 16, -1);
        else udp_send(o, p->at.ip, p->at.port, 3, p->token, 8, 0);
    }
}
static Peer *peer_of(O *o, u16 console, int make) {
    Peer *free_one = 0;
    for (Peer *p = o->peer; p < o->peer + PEERS; p++) {
        if (p->state && p->console == console) return p;
        if (!p->state && !free_one) free_one = p;
    }
    return make ? free_one : 0;
}

/* ---- the server's messages ---- */

static int type_of(u16 event) {
    switch (event) {
    case R_SEARCH: return T_SEARCH;
    case R_CREATE: case R_JOIN: return T_JOIN_A;
    case R_GET_INTERNAL: return T_JOIN;
    case R_EXT_LIST: return T_EXT_LIST;
    case R_LEAVE: return T_LEAVE;
    case E_JOINED: case E_LEFT: return T_MEMBER_UPDATE;
    case E_KICKED: case E_DESTROYED: return T_ROOM_UPDATE;
    case E_OWNER: return T_OWNER_UPDATE;
    case E_ROOM_DATA: return T_ROOM_DATA_UPDATE;
    }
    return T_NONE;
}

static int on_reply(O *o, u32 req, const u8 *b, u32 n) {
    Pending p = {0, 0, 0, 0, 0, 0};
    if (n < 8) return 0;
    lock(o);
    for (int i = 0; i < PENDING; i++)
        if (o->pend[i].id == req && req) { p = o->pend[i]; o->pend[i].id = 0; break; }
    unlock(o);
    if (!p.id || *(const u16 *)b != p.event) return 0;
    s32 err = *(const s32 *)(b + 4);
    int type = type_of(p.event);
    if (p.event == R_LEAVE && p.room == o->room) stand_up(o, p.ctx);
    if (err < 0) fail(o, &p, err);
    else if (type == T_NONE) push(o, 1, p.ctx, p.event, 0, p.id, 0, 0, &p, 0, 0);
    else if (!push_block(o, 1, p.ctx, p.event, p.id, 0, &p, b + 8, n - 8, type)) { fail(o, &p, (s32)ERR_SERVER); return 0; }
    return 1;
}

static int on_room_event(O *o, const u8 *b, u32 n) {
    if (n < 16) return 0;
    u64 room = *(const u64 *)b;
    u16 event = *(const u16 *)(b + 8), ctx = *(const u16 *)(b + 12);
    int type = type_of(event);
    if (event < 0x1000 || (event & 0xF000) == 0x7000 || !type) return 0;
    if (!room || room != o->room || !(o->seats & bit(ctx))) return 1;      /* about a room we have just left */
    if (!push_block(o, 2, ctx, event, 0, room, 0, b + 16, n - 16, type)) return 0;
    if (event == E_LEFT) {
        /* the member's number, from the block as it came: member at its first offset, checked just now */
        u16 member = *(const u16 *)(b + 16 + *(const u64 *)(b + 16) + 0x38);
        for (Way *w = o->way; w < o->way + LINKS; w++) if (w->member == member) w->ctxs = 0;
    }
    if (event == E_KICKED || event == E_DESTROYED) stand_up(o, ctx);
    return 1;
}

static int on_message(O *o, u16 type, u32 req, const u8 *b, u32 n) {
    u32 now = now_ms();
    if (o->phase == 1) {
        struct { u8 proof[32]; char name[16]; u32 lan; } m;
        if (type == CHALLENGE && n == 16) {
            Addr me;
            u32 len = sizeof me;
            memcpy(o->challenge, b, 16);
            proof(o, "client", m.proof);
            memcpy(m.name, mo_config.name, 16);
            if (!mo_config.base) sp_who(m.name);
            memset(&me, 0, sizeof me);
            p_getsockname(o->tcp - 1, &me, &len);
            m.lan = me.addr;
            return send_frame(o, PROOF, 0, &m, sizeof m);
        }
        if (type == WELCOME && n == 48) {
            proof(o, "server", m.proof);
            if (!same(m.proof, b, 32)) return 0;     /* not our server */
            memcpy(o->token, b + 32, 16);
            o->hello = o->pinged = now;
            o->hello_ok = 0;
            o->refused = 0;
            o->phase = 2;
            return 1;
        }
        if (type == REFUSED && n == 4) o->refused = *(const u32 *)b;
        return 0;
    }
    u64 room = n >= 8 ? *(const u64 *)b : 0;
    u16 console = n >= 10 ? *(const u16 *)(b + 8) : 0;
    Peer *p;
    switch (type) {
    case REPLY: return on_reply(o, req, b, n);
    case ROOM_EVENT: return on_room_event(o, b, n);
    case PEER: {
        if (n < 20) return 0;
        u32 count = *(const u16 *)(b + 10);
        if (count > PLACES || n != 20 + 8 * count) return 0;
        if (room != o->room || !(p = peer_of(o, console, 1)) || p->state > P_LOOK) return 1;
        p->state = P_LOOK;
        p->console = console;
        p->places = (u8)count;
        p->told = 0;
        p->next = now;
        memcpy(p->token, b + 12, 8);
        memcpy(p->place, b + 20, 8 * count);
        return 1;
    }
    case PATH: {
        if (n != 20) return 0;
        u16 status = *(const u16 *)(b + 10);
        if (room != o->room || !(p = peer_of(o, console, 0))) return 1;
        memcpy(&p->at, b + 12, 8);
        p->relay = !p->at.ip;
        if (p->relay) p->at.ip = o->ip;
        p->next = now;
        p->state = status == 1 ? P_HELLO : status == 2 ? P_ACTIVE : P_FREE;      /* the game hears of it with LINK */
        return 1;
    }
    case LINK: {
        if (n != 16) return 0;
        u16 ctx = console, member = *(const u16 *)(b + 10), there = *(const u16 *)(b + 12), up = *(const u16 *)(b + 14);
        Way *at = 0;
        if (room != o->room || !(o->seats & bit(ctx)) || !member) return 1;
        for (Way *w = o->way; w < o->way + LINKS; w++) {
            if (w->ctxs && w->member == member) { at = w; break; }
            if (!w->ctxs && !at) at = w;
        }
        if (up) {
            if (!at || !(p = peer_of(o, there, 0)) || p->state != P_ACTIVE) return 1;
            at->member = member;
            at->console = there;
            at->ctxs |= (u16)bit(ctx);
        } else if (at) at->ctxs &= (u16)~bit(ctx);
        push(o, 3, ctx, up ? S_ESTABLISHED : S_DEAD, up ? 0 : (s32)ERR_LOST, 0, room, member, 0, 0, 0);
        return 1;
    }
    case PONG: return 1;
    case INVITE:
        if (n != 24) return 0;
        memcpy(o->invite_from, b + 8, 16);
        o->invite = room;
        return 1;
    case CODE:
        if (n != 16) return 0;
        if (room == o->room) memcpy(o->code, b + 8, 8);
        return 1;
    case JEWELS_ARE:                             /* jewels_kept_by_server.c waits for it */
        if (n != 8) return 0;
        if (req == o->asked) {
            o->status = *(const u32 *)b;
            o->balance = *(const u32 *)(b + 4) & 0x7fffffff;
            __atomic_store_n(&o->answered, req, __ATOMIC_RELEASE);
        }
        return 1;
    case DATA: return sv_data((Link *)o, req, b, n);
    }
    return 0;
}

/* ---- the network thread ---- */

/* reads what has arrived and handles every whole message; 0 = the connection is over */
static int tcp_step(O *o, u32 now) {
    s64 n = p_recv(o->tcp - 1, o->rx + o->rxn, MAX_FRAME - o->rxn, DONTWAIT);
    if (n <= 0) return n < 0 && *p_errno() == 35;    /* EAGAIN: nothing yet */
    o->rxn += (u32)n;
    o->heard = now;
    u32 at = 0;
    while (o->rxn - at >= 12) {
        u8 *f = o->rx + at;
        u32 size = *(u32 *)f;
        if (size < 12 || size > MAX_FRAME) { o->bad++; return 0; }
        if (size > o->rxn - at) break;
        if (!on_message(o, *(u16 *)(f + 4), *(u32 *)(f + 8), f + 12, size - 12)) {
            if (o->phase == 2) o->bad++;
            return 0;
        }
        at += size;
    }
    o->rxn -= at;
    if (at) for (u32 i = 0; i < o->rxn; i++) o->rx[i] = o->rx[i + at];
    return 1;
}

static void session(O *o) {
    Addr a;
    s32 one = 1;
    o->base = mo_config.base;
    memcpy(o->key, mo_config.key, 32);
    if (!o->base) {
        if (!(o->base = sp_who(0)) || !sp_key(o->key, &o->ip, &o->port)) return;
    } else if (mo_config.ip) { o->ip = mo_config.ip; o->port = mo_config.port; }
    else if (!fs_find(&o->ip, &o->port) && !o->ip) return;     /* not to be found now: where it was the last time */
    s32 fd = p_socket(2, 1, 0);
    if (fd < 0) return;
    set_addr(&a, o->ip, o->port, 0);
    p_setsockopt(fd, 0xffff, 0x800, &one, 4);    /* SO_NOSIGPIPE: a lost connection is an error, not a signal */
    p_setsockopt(fd, 6, 1, &one, 4);             /* TCP_NODELAY */
    if (p_connect(fd, &a, 16) < 0) { p_close(fd); return; }
    o->rxn = 0;
    o->tcp = fd + 1;
    o->phase = 1;
    o->connects++;
    struct { u32 protocol, version; u64 base; u8 nonce[16]; } m = {PROTOCOL, mo_config.version, o->base, {0}};
    struct { u8 key[32]; Time t; u64 tsc; void *stack; u32 connects; } mix = {{0}, {0, 0}, __builtin_ia32_rdtsc(), &a, o->connects};
    u8 random[32];
    memcpy(mix.key, o->key, 32);
    clk_gettime(0, &mix.t);
    sha256(&mix, sizeof mix, random);            /* new every time; that is all this number is for */
    memcpy(o->nonce, random, 16);
    memcpy(m.nonce, random, 16);
    u32 start = o->heard = now_ms();
    if (send_frame(o, HELLO, 0, &m, sizeof m)) {
        for (;;) {
            u32 now = now_ms();
            if (!tcp_step(o, now) || now - o->heard > 45000 || (o->phase == 1 && now - start > 15000)) break;
            if (o->phase == 2) {
                if (!o->udp && lobby_started()) udp_open(o);
                udp_step(o, now);
                if (now - o->pinged > 15000) {
                    o->pinged = now;
                    if (!send_frame(o, PING, 0, 0, 0)) break;
                }
            }
            k_usleep(8000);
        }
    }
    /* over: the game hears that its requests failed and its room is gone */
    lock(o);
    o->phase = 0;
    o->tcp = 0;
    Pending lost[PENDING];
    memcpy(lost, o->pend, sizeof lost);
    memset(o->pend, 0, sizeof o->pend);
    unlock(o);
    p_close(fd);
    for (int i = 0; i < PENDING; i++) if (lost[i].id) fail(o, &lost[i], (s32)ERR_LOST);
    if (o->room) {
        struct { u8 cause, pad[3]; s32 err; u8 opt[24]; } d = {7, {0}, (s32)ERR_LOST, {0}};
        for (u16 ctx = 1; ctx <= CONTEXTS; ctx++) {
            if (!(o->seats & bit(ctx))) continue;
            for (Way *w = o->way; w < o->way + LINKS; w++)
                if (w->ctxs & bit(ctx)) push(o, 3, ctx, S_DEAD, (s32)ERR_LOST, 0, o->room, w->member, 0, 0, 0);
            push(o, 2, ctx, E_DESTROYED, 0, 0, o->room, 0, 0, &d, sizeof d);
        }
        left_room(o);
    }
}

static void *net_thread(void *arg) {
    O *o = arg;
    for (;;) {
        session(o);
        for (int i = 0; i < (o->refused ? 60 : 10); i++) k_usleep(1000000);
    }
    return 0;
}

/* connects, once: at the first Happy Jewels check (jewels_kept_by_server.c, its own thread) or when the lobby library starts */
API O *mo_start(void) {
    O *o = geto(), *was = 0;
    void *thread;
    if (o || !configured() || !(o = hd_malloc(sizeof(O)))) return o;
    memset(o, 0, sizeof *o);
    o->next_req = 0x40000000;                    /* the offline lobby counts from 1 */
    o->started = now_ms();
    O **at = __builtin_assume_aligned(hd_state + 0x78, 8);
    if (!__atomic_compare_exchange_n(at, &was, o, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        hd_free(o);
        return was;
    }
    k_thread(&thread, 0, net_thread, o, "HDOnline");
    return o;
}
API int mo_send(u16 type, u32 req, const void *body, u32 n) { return send_frame(geto(), type, req, body, n); }

/* from sceNpCheckCallback: the server's news, then the offline lobby's */
API void mo_poll(void) {
    LobbyHead *h = head();
    O *o = lobby_started() ? mo_start() : 0;
    for (int k = 0; o && h && k < 32; k++) {
        lock(o);
        Node *e = o->head;
        if (e && !(o->head = e->next)) o->tail = 0;
        unlock(o);
        if (!e) break;
        void *data = e->has_data ? e->data : 0;
        if (e->kind == 1 && e->cb) ((req_cb_t)e->cb)(e->ctx, e->req, e->event, e->err, data, e->arg);
        if (e->kind == 2 && h->room_cb) ((room_cb_t)h->room_cb)(e->ctx, e->room, e->event, data, h->room_arg);
        if (e->kind == 3 && h->sig_cb)
            ((void (*)(u16, u64, u16, u16, s32, void *))h->sig_cb)(e->ctx, e->room, e->member, e->event, e->err, h->sig_arg);
        hd_free(e);
    }
    m2_poll();
}

/* ---- the game's requests ---- */

static __attribute__((noinline)) int begin(Out *w, u16 ctx, u16 op) {
    w->n = 12;
    w->p = hd_malloc(MAX_FRAME);
    if (!w->p) return 0;
    put_u16(w, op);
    put_u16(w, ctx);
    return 1;
}
static const ReqOpt SILENT;                      /* nobody wants the answer */
static s32 ask(Out *w, u16 ctx, u16 op, u64 room, const ReqOpt *opt, u32 *id) {
    O *o = geto();
    LobbyHead *h = head();
    s32 result = (s32)ERR_INVALID_ARGUMENT;
    if (w->n <= MAX_FRAME) {
        Pending p = {0, op, ctx, room, h->def_cb, h->def_arg};
        if (opt == &SILENT) p.cb = 0;
        if (opt && opt->cb) { p.cb = opt->cb; p.arg = opt->arg; }
        int sent = 0, slot;
        lock(o);
        p.id = o->next_req++;
        for (slot = 0; slot < PENDING && o->pend[slot].id; slot++) {}
        if (o->tcp && o->phase == 2 && slot < PENDING) {
            o->pend[slot] = p;                   /* before sending: the answer may be faster than we are */
            *(u32 *)w->p = w->n;
            *(u32 *)(w->p + 4) = REQUEST;
            *(u32 *)(w->p + 8) = p.id;
            sent = p_send(o->tcp - 1, w->p, w->n, 0) == (s64)w->n;
            if (!sent) o->pend[slot].id = 0;
        }
        unlock(o);
        if (id) *id = p.id;
        if (!sent) fail(o, &p, (s32)ERR_LOST);
        result = 0;
    }
    hd_free(w->p);
    return result;
}

static u8 count_of(const void *p, u64 n, u8 most) { return p ? (n > most ? most : (u8)n) : 0; }
static __attribute__((noinline)) void put_bin(Out *w, const BinAttr *a) {
    u16 size = !a->data ? 0 : a->size > 512 ? 512 : (u16)a->size;
    put_u16(w, a->id);
    put_u16(w, size);
    put(w, a->data, size);
}
static __attribute__((noinline)) void put_bins(Out *w, const BinAttr *a, u64 n) {
    u8 c = count_of(a, n, 8);
    put_u8(w, c);
    for (u8 i = 0; i < c; i++) put_bin(w, &a[i]);
}
static void put_ints(Out *w, const IntAttr *a, u64 n) {
    u8 c = count_of(a, n, 8);
    put_u8(w, c);
    for (u8 i = 0; i < c; i++) { put_u16(w, a[i].id); put_u32(w, a[i].num); }
}
static void put_opt8(Out *w, const void *p) {    /* a flag and 8 bytes (a password or a group label) */
    u64 v = 0;
    if (p) memcpy(&v, p, 8);
    put_u8(w, p != 0);
    put_u64(w, v);
}
static void put_ids(Out *w, const u16 *a, u64 n) {
    u8 c = count_of(a, n, 32);
    put_u8(w, c);
    for (u8 i = 0; i < c; i++) put_u16(w, a[i]);
}

typedef struct { u8 op, pad[7]; IntAttr attr; } IntFilter;
typedef struct { u8 op, pad[7]; BinAttr attr; } BinFilter;
typedef struct {
    s32 option; u32 worldId; u64 lobbyId; u32 rangeStart, rangeMax, flagFilter, flagAttr;
    const IntFilter *ints; u64 nints;
    const BinFilter *bins; u64 nbins;
    const u16 *attr; u64 attrs;
} SearchFull;
typedef struct { u64 roomId; const IntAttr *ints; u64 nints; const BinAttr *search; u64 nsearch; const BinAttr *ext; u64 next; } SetExternalRequest;

/* who opens or joins a lobby: 0 for the player who started the game (their account signed in), else the console's number for this user; and their name */
static __attribute__((noinline)) void put_who(Out *w, u16 ctx) {
    LobbyHead *h = head();
    char name[20];
    s32 first = -1, user = h && ctx && ctx <= CONTEXTS ? h->user[ctx - 1] : 0;
    memset(name, 0, sizeof name);
    u_initial(&first);
    if (user <= 0) user = first;
    ma_online_id(user, name);
    put_u32(w, user == first ? 0 : (u32)user);
    put(w, name, 16);
}

/* no lobby on the server now, and one on this console is wanted: the player chose that (part "solo"), or did not set up a
 * server at all. If not, ask() answers that the connection is lost: a lobby is never quietly another one than it seems. */
static __attribute__((noinline)) int alone(void) {
    O *o = mo_start();
    return !o || (o->phase != 2 && mo_solo == SOLO);
}

API s32 mo_search_room(u16 ctx, const SearchFull *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || alone() || !begin(&w, ctx, R_SEARCH)) return m2_search_room(ctx, q, opt, id);
    put_u32(&w, q->worldId); put_u64(&w, q->lobbyId); put_u32(&w, q->rangeStart); put_u32(&w, q->rangeMax);
    put_u32(&w, q->flagFilter); put_u32(&w, q->flagAttr);
    u8 c = count_of(q->ints, q->nints, 8);
    put_u8(&w, c);
    for (u8 i = 0; i < c; i++) { put_u8(&w, q->ints[i].op); put_u16(&w, q->ints[i].attr.id); put_u32(&w, q->ints[i].attr.num); }
    c = count_of(q->bins, q->nbins, 8);
    put_u8(&w, c);
    for (u8 i = 0; i < c; i++) { put_u8(&w, q->bins[i].op); put_bin(&w, &q->bins[i].attr); }
    put_ids(&w, q->attr, q->attrs);
    return ask(&w, ctx, R_SEARCH, 0, opt, id);
}

API s32 mo_create_join_room(u16 ctx, const CreateJoinRequestA *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || alone() || !begin(&w, ctx, R_CREATE)) return m2_create_join_room(ctx, q, opt, id);
    put_who(&w, ctx);
    put_u16(&w, q->maxSlot); put_u8(&w, q->teamId); put_u32(&w, q->flags); put_u32(&w, q->worldId); put_u64(&w, q->lobbyId);
    put_opt8(&w, q->roomPasswd);
    put_u64(&w, q->passwdSlotMask ? *q->passwdSlotMask : 0);
    u8 c = count_of(q->groupConfig, q->groupConfigs, 8);
    put_u8(&w, c);
    for (u8 i = 0; i < c; i++) {
        const GroupConfig *g = &q->groupConfig[i];
        put_u32(&w, g->slots); put_u8(&w, g->hasLabel);
        put(&w, &g->label, 8);
        put_u8(&w, g->hasPassword);
    }
    put_opt8(&w, q->joinGroupLabel);
    put_bins(&w, q->internalBinAttr, q->internalBinAttrs);
    put_ints(&w, q->extSearchInt, q->extSearchInts);
    put_bins(&w, q->extSearchBin, q->extSearchBins);
    put_bins(&w, q->extBin, q->extBins);
    put_bins(&w, q->memberBin, q->memberBins);
    return ask(&w, ctx, R_CREATE, 0, opt, id);
}

API s32 mo_join_room(u16 ctx, const JoinRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !geto() || q->roomId < ONLINE_ROOM || !begin(&w, ctx, R_JOIN)) return m2_join_room(ctx, q, opt, id);
    put_who(&w, ctx);
    put_u64(&w, q->roomId); put_u8(&w, q->teamId); put_u32(&w, q->flags);
    put_opt8(&w, q->passwd);
    put_opt8(&w, q->label);
    put_bins(&w, q->bin, q->bins);
    return ask(&w, ctx, R_JOIN, q->roomId, opt, id);
}

API s32 mo_leave_room(u16 ctx, const RoomIdRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !geto() || q->roomId < ONLINE_ROOM || !begin(&w, ctx, R_LEAVE)) return m2_leave_room(ctx, q, opt, id);
    put_u64(&w, q->roomId);
    return ask(&w, ctx, R_LEAVE, q->roomId, opt, id);
}

API s32 mo_room_ext_list(u16 ctx, const ExtListRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !q->roomId || !q->roomIds || !geto() || q->roomId[0] < ONLINE_ROOM || !begin(&w, ctx, R_EXT_LIST))
        return m2_room_ext_list(ctx, q, opt, id);
    u8 c = count_of(q->roomId, q->roomIds, 20);
    put_u8(&w, c);
    for (u8 i = 0; i < c; i++) put_u64(&w, q->roomId[i]);
    put_ids(&w, q->attrId, q->attrIds);
    return ask(&w, ctx, R_EXT_LIST, 0, opt, id);
}

API s32 mo_set_room_external(u16 ctx, const SetExternalRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !geto() || q->roomId < ONLINE_ROOM || !begin(&w, ctx, R_SET_EXTERNAL)) return m2_set_room_external(ctx, q, opt, id);
    put_u64(&w, q->roomId);
    put_ints(&w, q->ints, q->nints);
    put_bins(&w, q->search, q->nsearch);
    put_bins(&w, q->ext, q->next);
    return ask(&w, ctx, R_SET_EXTERNAL, q->roomId, opt, id);
}

API s32 mo_set_room_internal(u16 ctx, const SetRoomInternalRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !geto() || q->roomId < ONLINE_ROOM || !begin(&w, ctx, R_SET_INTERNAL)) return m2_set_room_internal(ctx, q, opt, id);
    put_u64(&w, q->roomId); put_u32(&w, q->flagFilter); put_u32(&w, q->flagAttr);
    put_bins(&w, q->bin, q->bins);
    return ask(&w, ctx, R_SET_INTERNAL, q->roomId, opt, id);
}

API s32 mo_get_room_internal(u16 ctx, const RoomIdRequest *q, const ReqOpt *opt, u32 *id) {
    Out w;
    if (!q || !geto() || q->roomId < ONLINE_ROOM || !begin(&w, ctx, R_GET_INTERNAL)) return m2_get_room_internal(ctx, q, opt, id);
    put_u64(&w, q->roomId);
    return ask(&w, ctx, R_GET_INTERNAL, q->roomId, opt, id);
}

/* a player of this console signs out: their place in the lobby is free again */
API s32 mo_destroy_ctx(u16 ctx) {
    O *o = geto();
    Out w;
    if (o && o->seats & bit(ctx) && begin(&w, ctx, R_LEAVE)) {
        u64 room = o->room;
        put_u64(&w, room);
        ask(&w, ctx, R_LEAVE, room, &SILENT, 0);
    }
    return m2_destroy_ctx(ctx);
}

/* where the game sends its co-op traffic for a member; the address only counts while the path is up */
static int path_to(u16 ctx, u64 room, u16 member, Place *at) {
    O *o = geto();
    int up = 0;
    if (!o || room != o->room) return 0;
    for (Way *w = o->way; w < o->way + LINKS; w++)
        if (w->member == member && w->ctxs & bit(ctx))
            for (Peer *p = o->peer; p < o->peer + PEERS; p++)
                if (p->state == P_ACTIVE && p->console == w->console) { *at = p->at; up = 1; }
    return up;
}
API s32 mo_conn_status(u16 ctx, u64 room, u16 member, s32 *status, u32 *addr, u16 *port) {
    Place at = {0, 0, 0};
    if (room < ONLINE_ROOM) return m2_conn_status(ctx, room, member, status, addr, port);
    int up = path_to(ctx, room, member, &at);
    if (status) *status = up ? 2 : 0;
    if (addr) *addr = at.ip;
    if (port) *port = at.port;
    return 0;
}
/* code 5 = the "mapped" address: OUR OWN, as the other player sees it (the other one's is told by mo_conn_status). The game keeps
 * it under our own member number (0x8d0aa0). When a dungeon starts, players with the same address and port are taken for one
 * console (MemberStart_Script 0xc5d000): with the other player's address here no inputs were sent. */
API s32 mo_conn_info(u16 ctx, u64 room, u16 member, s32 code, void *info) {
    Place at;
    if (room < ONLINE_ROOM || code != 5 || !info || !path_to(ctx, room, member, &at)) return m2_conn_info();
    at = geto()->me;
    if (!at.port) { at.ip = 0x0100007F; at.port = be16(P2P_PORT); }        /* not told yet: 127.0.0.1, any but the others' */
    memcpy(info, &at, 6);
    return 0;
}

/* ---- for join_a_friend.c ---- */

/* the lobby the player chose to join on the web page, once; 0 = none */
API u64 mo_take_invite(int take) {
    O *o = geto();
    if (!online(o) || !lobby_started()) return 0;
    return take ? __atomic_exchange_n(&o->invite, 0, __ATOMIC_ACQ_REL) : o->invite;
}
API u64 mo_room(void) {                          /* its number, 0 = none */
    O *o = geto();
    return online(o) ? o->room : 0;
}
API const char *mo_code(void) {                  /* the code of the online lobby we are in, "" = none */
    O *o = geto();
    return online(o) ? o->code : "";
}
