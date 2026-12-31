/* Happy Jewels for Happy Dungeons PS4 v01.15 without the PlayStation Store, kept between sessions (patch 14).
 *
 * The jewel balance is the PSN entitlement "HJEWEL" (service, consumable). The game reads it and spends it through the
 * entitlement manager: 0xd64350 fetches (patch 14 makes it succeed locally) and 0xd646d0 parses the answer into a
 * record. That parser is replaced by jw_parse:
 *   record +0x00 u32 type (1 = service), +0x04 u16 flags (0x0100 = consumable), +0x40 u32 use_count,
 *   +0x44 u32 use_limit = the balance (Sony's consumable use_limit is what is left; a consume lowers it).
 *   mode 0: read. Fills an empty record (type 0) with the saved balance, keeps a filled one (a refresh must not give
 *           spent jewels back).
 *   mode n > 0: n jewels were consumed: limit -= n (not below 0), count += n, and the new balance is saved.
 * Each player has their own balance: jw_fetch, the patched entitlement request 0xd64350 (rdi manager,
 * esi user), notes the user at hd_state +0x64; the balance lives in HD_PREFIX "jewels_<account>" (next to the
 * saves; account as in console_users_signed_in.c: 0x48440001_00000000 + user ID): "HDJW", u32 balance, u32 ~balance. A player with no
 * file takes over the balance from before per-player jewels (HD_PREFIX "jewels") once; that file is then marked
 * "HDJC" (claimed, balance kept for reference). No file at all, or a damaged one: JEWELS.
 *
 * Built by build_patches.py (clang + ld.lld) into the body of 0xd64350, which patch 14 makes return at once
 * (nothing else jumps into it). No writable data; all addresses RIP-relative.
 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef long long s64;

#define HID __attribute__((visibility("hidden")))
#define API __attribute__((used, visibility("hidden")))

extern int k_open(const char *path, int flags, int mode) HID;   /* sceKernelOpen */
extern s64 k_read(int fd, void *buf, unsigned long size) HID;    /* sceKernelRead */
extern s64 k_write(int fd, const void *buf, unsigned long size) HID;   /* sceKernelWrite */
extern int k_close(int fd) HID;                                 /* sceKernelClose */
extern u8 hd_state[] HID;

#define MAGIC 0x574A4448u    /* "HDJW" */
#define CLAIMED 0x434A4448u  /* "HDJC" */
static const char OLD[] = HD_PREFIX "jewels";

/* HD_PREFIX "jewels_" + the current player's account in 16 hex digits */
static void own_path(char *out)
{
    const char *s = HD_PREFIX "jewels_";
    while (*s) *out++ = *s++;
    unsigned long long account = 0x4844000100000000ULL | *(u32 *)(hd_state + 0x64);
    for (int i = 15; i >= 0; i--)
        *out++ = "0123456789abcdef"[(account >> (4 * i)) & 15];
    *out = 0;
}

static int read_file(const char *path, u32 buf[3])
{
    int fd = k_open(path, 0, 0);    /* O_RDONLY */
    if (fd < 0)
        return 0;
    s64 got = k_read(fd, buf, 12);
    k_close(fd);
    return got == 12 && buf[2] == ~buf[1];
}

static void write_file(const char *path, u32 magic, u32 balance)
{
    u32 buf[3] = {magic, balance, ~balance};
    int fd = k_open(path, 0x601, 0666);   /* O_WRONLY | O_CREAT | O_TRUNC */
    if (fd < 0)
        return;
    k_write(fd, buf, sizeof buf);
    k_close(fd);
}

static void save(u32 balance)
{
    char path[64];
    own_path(path);
    write_file(path, MAGIC, balance);
}

static u32 load(void)
{
    char path[64];
    u32 buf[3];
    own_path(path);
    if (read_file(path, buf))
        return buf[0] == MAGIC ? buf[1] : JEWELS;
    u32 balance = JEWELS;
    if (read_file(OLD, buf) && buf[0] == MAGIC) {      /* the balance from before per-player jewels, once */
        balance = buf[1];
        write_file(OLD, CLAIMED, balance);
    }
    save(balance);
    return balance;
}

/* the entitlement request 0xd64350: a one-byte body (success), and remember whose jewels these are */
API int jw_fetch(u8 *manager, int user)
{
    *(unsigned long long *)(manager + 0x10e0) = 1;
    *(u32 *)(hd_state + 0x64) = (u32)user;
    return 0;
}

API int jw_parse(void *manager, u8 *record, int mode)
{
    (void)manager;
    u32 *type = (u32 *)record;
    u32 *count = (u32 *)(record + 0x40), *limit = (u32 *)(record + 0x44);
    if (mode == 0) {
        if (*type == 0) {
            *type = 1;
            *(u16 *)(record + 4) = 0x0100;
            *count = 0;
            *limit = load();
        }
        return 1;
    }
    u32 n = (u32)mode;
    if (n > *limit)
        n = *limit;
    *limit -= n;
    *count += n;
    save(*limit);
    return 1;
}
