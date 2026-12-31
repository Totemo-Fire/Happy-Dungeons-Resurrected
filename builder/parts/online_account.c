/* Who the player is, in patches with an online account (see online_lobby_client.c).
 *
 * Players' account numbers travel between the games, so each must be different; the offline ones are made from the
 * console's local user number and are the same on every console. With an account in the patch the player who started
 * the game is 0x4845 and the account's number; a second local player gets one made from both. The save calls
 * (saves_kept_by_server.c) translate back to the offline number to know whose save it is. The account is the one in the patch or, on shadPS4, the emulator's login; without a login
 * the numbers and names are the offline ones. */
#include "online_config.h"

#define ACCOUNT_BASE 0x4844000100000000ULL       /* console_users_signed_in.c */
#define MASK48 0xFFFFFFFFFFFFULL

extern s32 u_list(s32 ids[4]) HID;
extern s32 u_initial(s32 *user) HID;
extern s32 us_account_id(s32 user, u64 *out) HID;                 /* console_users_signed_in.c */
extern s32 us_online_id(s32 user, char *out) HID;

extern u64 sp_who(char *name) HID;                                /* sign_in_with_shadps4.c */

API u64 ma_own(void) { return !configured() ? 0 : mo_config.base ? mo_config.base : sp_who(0); }
API u64 ma_of(u64 own, s32 user) {               /* also for an account that is not signed in now (saves_kept_by_server.c) */
    s32 first = -1;
    if (!own) return ACCOUNT_BASE | (u32)user;
    u_initial(&first);
    if (user == first) return 0x4845ULL << 48 | (own & MASK48);
    return 0x4846ULL << 48 | ((own ^ (u64)(u32)user << 16) & MASK48);
}
static u64 account_of(s32 user) { return ma_of(ma_own(), user); }
API u64 ma_local(u64 account) {
    s32 ids[4] = {-1, -1, -1, -1};
    if (account >> 48 != 0x4845 && account >> 48 != 0x4846) return account;
    u_list(ids);
    for (int i = 0; i < 4; i++)
        if (ids[i] != -1 && account_of(ids[i]) == account) return ACCOUNT_BASE | (u32)ids[i];
    s32 first = -1;
    u_initial(&first);
    return ACCOUNT_BASE | (u32)first;
}
API s32 ma_account_id(s32 user, u64 *out) {
    s32 r = us_account_id(user, out);            /* also takes over saves from before there were accounts */
    if (configured()) *out = account_of(user);
    return r;
}
API s32 ma_online_id(s32 user, char *out) {
    s32 first = -1;
    s32 r = us_online_id(user, out);
    u_initial(&first);
    if (configured() && user == first) {
        if (!mo_config.base) sp_who(out);
        else for (int i = 0; i < 16; i++) out[i] = mo_config.name[i];
    }
    return r;
}
API void ma_me(s32 user, u64 *account, char *name) {       /* a member of the offline lobby (us_me) */
    if (user <= 0) u_initial(&user);
    ma_account_id(user, account);
    ma_online_id(user, name);
}
