/* Every console user signed in as themselves, for Happy Dungeons PS4 v01.15 offline (part "signin").
 *
 * The fake PSN sign-in used to give every user the same answers (online ID "Player", one account ID), so a second
 * local user (a guest or another profile) became a copy of the first: same name, same account, same save files
 * (the account ID is part of the save file names). Now each user is answered on their own:
 *   us_online_id    sceNpGetOnlineId: the user's console profile name (sceUserServiceGetUserName), else ONLINE_ID.
 *   us_account_id   sceNpGetAccountIdA: ACCOUNT_BASE | user ID, so each user has their own save files.
 *                   Old saves were made under the single ACCOUNT_ID: the first user asked for whom no save exists
 *                   gets a copy of them (marker file HD_PREFIX "olduser"; the old files are left as they were).
 *   us_check        from sceNpCheckCallback: delivers "reachable" and "signed in" once to every logged-in user
 *                   (used to be the initial user only), again after a user logs out and back in.
 *   us_me           a member of the offline lobby: this user's account ID and online ID.
 * The PSN state callbacks are stored by the sign-in cave at hd_state +0x00/+0x08 (state) and +0x10/+0x18
 * (reachability); the users already told are kept at hd_state +0x50 (4 x u32, 0 = none).
 *
 * Built by build_patches.py (clang + ld.lld) after the save cave. No writable data; all addresses RIP-relative.
 */
typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef long long s64;

#define HID __attribute__((visibility("hidden")))
#define API __attribute__((used, visibility("hidden")))

extern u8 hd_state[] HID;
extern int k_open(const char *path, int flags, int mode) HID;            /* sceKernelOpen */
extern s64 k_read(int fd, void *buf, unsigned long size) HID;             /* sceKernelRead */
extern s64 k_write(int fd, const void *buf, unsigned long size) HID;      /* sceKernelWrite */
extern int k_close(int fd) HID;                                          /* sceKernelClose */
extern int u_name(int user, char *name, unsigned long size) HID;         /* sceUserServiceGetUserName */
extern int u_list(int ids[4]) HID;                                       /* sceUserServiceGetLoginUserIdList */
extern int u_initial(int *user) HID;                                     /* sceUserServiceGetInitialUser */

#define ACCOUNT_BASE 0x4844000100000000ULL
#define SLOTS 5                                /* the game's save slots 1..5 */

typedef void (*StateCb)(int user, int state, void *userdata);

static u64 account_of(int user) { return ACCOUNT_BASE | (u32)user; }

static char *put_hex(char *p, u64 v, int digits)
{
    for (int i = digits - 1; i >= 0; i--)
        *p++ = "0123456789abcdef"[(v >> (4 * i)) & 15];
    return p;
}

/* HD_PREFIX <account 16 hex>_<slot 8 hex><suffix>, like the save cave's names */
static void save_path(char *out, u64 account, u32 slot, const char *suffix)
{
    const char *s = HD_PREFIX;
    while (*s) *out++ = *s++;
    out = put_hex(out, account, 16);
    *out++ = '_';
    out = put_hex(out, slot, 8);
    while (*suffix) *out++ = *suffix++;
    *out = 0;
}

static int exists(const char *path)
{
    int fd = k_open(path, 0, 0);
    if (fd < 0) return 0;
    k_close(fd);
    return 1;
}

static void copy_file(const char *from, const char *to)
{
    char buf[2048];
    int in = k_open(from, 0, 0);
    if (in < 0) return;
    int out = k_open(to, 0x601, 0666);          /* O_WRONLY | O_CREAT | O_TRUNC */
    if (out >= 0) {
        s64 n;
        while ((n = k_read(in, buf, sizeof buf)) > 0)
            k_write(out, buf, (unsigned long)n);
        k_close(out);
    }
    k_close(in);
}

static const char MARKER[] = HD_PREFIX "olduser";

/* The first user without saves of their own takes over the saves made before per-user accounts. */
static void adopt_old_saves(u64 account)
{
    char a[64], b[64];
    if (exists(MARKER)) return;
    for (u32 s = 1; s <= SLOTS; s++) {
        save_path(a, account, s, ".bin");
        if (exists(a)) return;                    /* this user already has saves */
    }
    save_path(a, ACCOUNT_ID, 1, ".bin");
    if (!exists(a)) return;                       /* no old saves (yet): decide later */
    for (u32 s = 1; s <= SLOTS; s++) {
        save_path(a, ACCOUNT_ID, s, ".bin"); save_path(b, account, s, ".bin"); copy_file(a, b);
        save_path(a, ACCOUNT_ID, s, ".bak"); save_path(b, account, s, ".bak"); copy_file(a, b);
    }
    int fd = k_open(MARKER, 0x601, 0666);
    if (fd >= 0) {
        k_write(fd, a + sizeof HD_PREFIX - 1, 16);   /* the old account, for reference */
        k_close(fd);
    }
}

static void online_id(int user, char *out)          /* SceNpOnlineId: char data[16]; char term; char dummy[3] */
{
    char name[20];
    for (int i = 0; i < 20; i++) name[i] = out[i] = 0;
    if (u_name(user, name, 17) < 0 || !name[0]) {
        const char *s = ONLINE_ID;
        for (int i = 0; s[i]; i++) name[i] = s[i];
    }
    for (int i = 0; i < 16 && name[i]; i++) out[i] = name[i];
}

API int us_online_id(int user, char *out)
{
    online_id(user, out);
    return 0;
}

API int us_account_id(int user, u64 *out)
{
    u64 account = account_of(user);
    adopt_old_saves(account);
    *out = account;
    return 0;
}

API void us_me(int user, u64 *account, char *oid)
{
    if (user <= 0) u_initial(&user);
    *account = account_of(user);
    online_id(user, oid);
}

API void us_check(void)
{
    u32 *told = (u32 *)(hd_state + 0x50);
    int ids[4] = {-1, -1, -1, -1};
    StateCb state = *(StateCb *)(hd_state + 0x00), reach = *(StateCb *)(hd_state + 0x10);
    if (!state || u_list(ids) < 0) return;
    for (int t = 0; t < 4; t++) {                 /* forget users who logged out */
        int in = 0;
        for (int i = 0; i < 4; i++)
            if (ids[i] != -1 && (u32)ids[i] == told[t]) in = 1;
        if (!in) told[t] = 0;
    }
    for (int i = 0; i < 4; i++) {
        if (ids[i] == -1 || ids[i] == 0) continue;
        int known = 0, free_slot = -1;
        for (int t = 0; t < 4; t++) {
            if (told[t] == (u32)ids[i]) known = 1;
            if (!told[t] && free_slot < 0) free_slot = t;
        }
        if (known || free_slot < 0) continue;
        told[free_slot] = (u32)ids[i];
        if (reach) reach(ids[i], 2, *(void **)(hd_state + 0x18));   /* reachable */
        state(ids[i], 2, *(void **)(hd_state + 0x08));               /* signed in */
    }
}
