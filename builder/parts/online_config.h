/* What the online files (online_lobby_client.c, online_account.c, join_a_friend.c) share: the patch's config block. */
#include "matching_types.h"

#ifdef HD_HOST                                   /* the PC test build (online_client_on_a_pc.c) */
#define HID
#define API __declspec(dllexport)
#endif
#ifndef HID
#define HID __attribute__((visibility("hidden")))
#define API __attribute__((used, visibility("hidden")))
#endif

#define MAGIC 0x314E4F48u                        /* "HON1" */

typedef struct {
    u32 magic, version;
    u32 ip;                                      /* network order; 0 = host has the server's name */
    u16 port;                                    /* network order */
    u16 zero;
    u64 base;                                    /* xuidBase of the account; 0 = the player is shadPS4's login (sign_in_with_shadps4.c), and everything below is empty */
    u8 key[32];                                  /* made from the account's secret (hd_online.py account_key) */
    char name[16];
    u8 pad[8];
    char host[80];                               /* name of the server, ends with 0; empty = ip is its number */
} Config;
_Static_assert(sizeof(Config) == 160, "build_patches.py online_config");

/* The start of the online state (online_lobby_client.c), pointer at hd_state + 0x78: what jewels_kept_by_server.c uses.
 * phase: 0 not connected, 1 signing in, 2 online. refused: why the server said no. started: when the network thread began
 * (ms). asked, answered: number of the last Happy Jewels question and of its answer, which is in status and balance.
 * undo: a spend whose answer never came. login, login_name: shadPS4's login (0 not asked yet, 1 nobody); web: its number for web questions; dialog: shadPS4's
 * own invitation window is open, not our message. get, get_req: questions with big answers (sv_fetch), one for the saves and one for the event files. visit: counts the
 * visits to the title screen. saves, events, events_at: of saves_kept_by_server.c and events_from_server.c. */
typedef struct { volatile u32 lock, req, got, done; u32 most; u8 *buf; } Get;      /* done: 1 all there, 2 broken */
#define LINK_FIELDS \
    volatile s32 phase; \
    volatile u32 refused, started, asked, answered, status, balance; \
    u32 fresh, undo_guest; \
    u64 undo; \
    volatile u64 login; \
    s32 web; \
    u32 dialog; \
    char login_name[16]; \
    Get get[2]; \
    volatile u32 get_req, visit, events_at; \
    void *saves, *events;
typedef struct { LINK_FIELDS } Link;

extern const Config mo_config HID;               /* a patch line of its own (part "online") */
#define SOLO 0x4F4C4F53u                         /* "SOLO" */
extern const u32 mo_solo HID;                    /* a patch line of its own (part "solo"): SOLO = without the server the game gets the offline lobby */
static inline int configured(void) { return mo_config.magic == MAGIC; }
static inline int with_login(void) { return configured() && !mo_config.base; }
