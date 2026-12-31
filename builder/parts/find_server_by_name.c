/* Online play: finds the number of a server that is given by its name (mo_config.host). Called by online_lobby_client.c on its own thread
 * before every connection, so a server that moves needs no new patch, and the game never waits for this.
 *
 * Sockets only take numbers, and the game imports nothing that looks a name up (and may not ask for it: sceKernelDlsym refuses
 * functions of system modules to games of SDK 4.00 and newer). Its web functions take names, the system looks them up. So the
 * server is asked http://<name>:<port>/hd/find on its ordinary port and answers one line: HD1 <a.b.c.d> <port>.
 * The answer is not trusted more than a name lookup would be: whoever is there still has to prove the player's key (proof()).
 * The calls, their order and their "not finished yet" are those of the game's own requests (HttpRequest_Create 0xd83d30,
 * HttpRequest_Wait 0xd83f60, HttpRequest_Close 0xd837d0). */
#include "online_config.h"

typedef struct { u64 sec, nsec; } Time;
typedef struct { u32 events, detail; s32 id; u32 pad; void *arg; } Event;

extern u8 *volatile psn_libs HID;                /* *0x4fbc860: +0x108 the web library is ready (byte), +0x10c its number */
extern s32 clk_gettime(s32 id, Time *t) HID;
extern s32 k_usleep(u32 us) HID;
extern s32 h_template(s32 ctx, const char *agent, s32 version, s32 proxy) HID;
extern s32 h_nonblock(s32 id, s32 on) HID;
extern s32 h_epoll(s32 ctx, void **ep) HID;
extern s32 h_connection(s32 tmpl, const char *url, s32 keep) HID;
extern s32 h_request(s32 conn, s32 method, const char *url, u64 size) HID;
extern s32 h_set_epoll(s32 req, void *ep, void *arg) HID;
extern s32 h_send(s32 req, const void *data, u64 size) HID;
extern s32 h_wait(void *ep, void *events, s32 max, s32 us) HID;
extern s32 h_status(s32 req, s32 *status) HID;
extern s32 h_read(s32 req, void *buf, u64 n) HID;
extern s32 h_unset_epoll(s32 req) HID;
extern s32 h_del_request(s32 req) HID;
extern s32 h_del_epoll(s32 ctx, void *ep) HID;
extern s32 h_del_connection(s32 conn) HID;
extern s32 h_del_template(s32 tmpl) HID;

#define AGAIN ((s32)0x80431082)                  /* not finished yet */
#define BUSY ((s32)0x80431021)                   /* the game takes it for the same when it sends */
#define LOST 0x20018                             /* events that the game takes for a failure */
#define LIMIT 20                                 /* seconds */

static u64 seconds(void) { Time t = {0, 0}; clk_gettime(4, &t); return t.sec; }
static char *put(char *t, const char *s) { while (*s) *t++ = *s++; *t = 0; return t; }

/* a number up to `most` at *p, which goes behind it; -1 = none */
static s32 number(const char **p, u32 most) {
    u32 v = 0, n = 0;
    for (; **p >= '0' && **p <= '9'; n++) if ((v = v * 10 + (u32)(*(*p)++ - '0')) > most) return -1;
    return n ? (s32)v : -1;
}
/* "HD1 a.b.c.d port", then the end or a blank */
API int fs_answer(const char *p, u32 *ip, u16 *port) {
    u32 a = 0;
    if (p[0] != 'H' || p[1] != 'D' || p[2] != '1' || p[3] != ' ') return 0;
    p += 4;
    for (int i = 0; i < 4; i++) {
        s32 v = number(&p, 255);
        if (v < 0 || *p++ != (i < 3 ? '.' : ' ')) return 0;
        a |= (u32)v << 8 * i;
    }
    s32 v = number(&p, 65535);
    if (v <= 0 || (u8)*p > ' ' || !(a & 255) || (a & 255) >= 224) return 0;
    *ip = a;
    *port = (u16)(v >> 8 | v << 8);
    return 1;
}

/* 1: *ip and *port (network order) are the server's. 0: they stay as they were */
API int fs_find(u32 *ip, u16 *port) {
    u8 *libs = psn_libs;
    char url[128], text[64], digits[6];
    s32 tmpl, conn = 0, req = 0, r, step = 0, code = 0;
    u32 got = 0, p = (u32)(mo_config.port >> 8 | (mo_config.port & 255) << 8);
    void *ep = 0;
    int found = 0;
    if (!libs || !libs[0x108]) return 0;
    s32 ctx = *(s32 *)(libs + 0x10c);
    char *at = put(put(put(url, "http://"), mo_config.host), ":"), *d = digits + 5;
    *d = 0;
    do *--d = (char)('0' + p % 10); while (p /= 10);
    put(put(at, d), "/hd/find");
    if ((tmpl = h_template(ctx, "HappyDungeons", 2, 1)) < 0) return 0;
    if (h_nonblock(tmpl, 1) < 0 || h_epoll(ctx, &ep) < 0 || (conn = h_connection(tmpl, url, 0)) < 0
        || (req = h_request(conn, 0, url, 0)) < 0 || h_set_epoll(req, ep, 0) < 0) goto out;
    for (u64 end = seconds() + LIMIT; seconds() < end;) {
        if (step == 0) r = h_send(req, 0, 0);
        else if (step == 1) r = h_status(req, &code);
        else r = h_read(req, text + got, sizeof text - 1 - got);
        if (r == AGAIN || (r == BUSY && !step)) {
            Event e = {0, 0, 0, 0, 0};
            r = h_wait(ep, &e, 1, 1000);
            if (r < 0 || (r && e.id == req && e.events & LOST)) break;
            k_usleep(8000);
            continue;
        }
        if (r < 0 || (step == 1 && code != 200)) break;
        if (step < 2) { step++; continue; }
        got += (u32)r;
        if (r && got < sizeof text - 1) continue;
        text[got] = 0;
        found = fs_answer(text, ip, port);
        break;
    }
out:
    if (req > 0) { h_unset_epoll(req); h_del_request(req); }
    if (ep) h_del_epoll(ctx, ep);
    if (conn > 0) h_del_connection(conn);
    h_del_template(tmpl);
    return found;
}
