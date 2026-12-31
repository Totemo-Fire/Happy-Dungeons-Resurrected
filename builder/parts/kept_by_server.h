/* What saves_kept_by_server.c and events_from_server.c share: a question to the online server whose answer can be big (PROTOCOL.md, 19 to 25). */
#include "online_config.h"

enum { SAVES_ASK = 19, SAVE_GET, SAVE_PUT, SAVE_COMMIT, EVENTS_ASK, EVENT_GET };
#define FOR_SAVES 0                              /* who asks: each has one question at a time */
#define FOR_EVENTS 1
#define PIECE 8192

extern Link *mo_start(void) HID;                 /* online_lobby_client.c */
extern int mo_send(u16 type, u32 req, const void *body, u32 n) HID;
extern s32 clk_gettime(s32 id, u64 *t) HID;
extern s32 k_usleep(u32 us) HID;
extern void *hd_malloc(u64 size) HID;
extern void hd_free(void *p) HID;
extern u64 ma_own(void) HID;                     /* online_account.c */

extern int sv_connected(Link *l) HID;            /* waits a little while for the connection; 0 = there is none */
extern s32 sv_fetch(Link *l, int who, u16 type, const void *body, u32 n, void *buf, u32 most) HID;    /* bytes of the answer, -1 = none */
