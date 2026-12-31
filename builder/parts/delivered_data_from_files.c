/* Delivered data from local files for Happy Dungeons PS4 v01.15 (shops, Happy Cards, events, pictures).
 *
 * At the title screen the game downloads a list of up to 44 files (the "Vulcan" title delivery) and then the files.
 * Without the server that never happens (patch 2 answers "done, no data"), so shops and Happy Cards say "Treasure
 * House is currently closed. You do not have the relevant data to access this." This code fills the delivery's slot
 * table from files in /download0/serverdata/ instead (shadPS4: user/download/CUSA09120/serverdata, next to the
 * saves), and the game's own code then uses them as if they had been downloaded.
 *
 * The slot table belongs to the delivery request object 0x5071f18: slot i at +0x450 + i * 0x2b0 holds
 *   +0x00 u32 state  (0 = nothing, 1 = downloaded, 3 = no change; read by 0x923740)
 *   +0x08 data pointer, +0x18 size  (read by 0x923790)
 * The request's start (0x923330) zeroes only the states. The job (0x5760250, dispatcher 0x997640) then, in state 5
 * (0x997ef0), walks slots 0-11 until each is marked done (bits at job +0x2b0). A slot in state 0 is skipped but
 * never marked done, so the job would wait forever; state 3 marks it done with no data (the
 * handlers of slots 0, 1, 6, 7 and 11 also accept no data). A slot in state 1 whose data starts
 * with ZRES or BRES is registered under its name with 0x155920 (DLCPermission, Presentation, ItemShopCatalog,
 * HappyCard, EventGacha, EventOrder, EventBonus); slots 0, 1, 6, 7 and 11 have handlers of their own. Pictures
 * (slots 12-43) are taken by the dispatcher itself while job byte +0x11 is set (state 4 sets it, after state 3
 * emptied the picture table): state 1 = data, state 3 = done without data; it waits until every picture slot is one
 * of those.
 *
 * Built by build_patches.py (clang + ld.lld), placed in the unreachable body of 0xe2f880 (patch 10 makes it return
 * at once). No writable data; all addresses RIP-relative.
 */
typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef long long s64;

#define HID __attribute__((visibility("hidden")))
#define API __attribute__((used, visibility("hidden")))

extern u8 hd_delivery[] HID;                                 /* the delivery request object, 0x5071f18 */
extern void *hd_malloc(u64 size) HID;                        /* libc malloc (import stub) */
extern void hd_free(void *p) HID;                            /* libc free (import stub) */
extern int k_open(const char *path, int flags, int mode) HID;    /* sceKernelOpen */
extern s64 k_read(int fd, void *buf, u64 size) HID;              /* sceKernelRead */
extern s64 k_lseek(int fd, s64 offset, int whence) HID;          /* sceKernelLseek */
extern int k_close(int fd) HID;                                  /* sceKernelClose */

#define SLOTS 44
#define MAX_FILE (64u << 20)

/* File name of each slot, in slot order (the eboot's label table at 0x28f4a00.., file-name table 0x28f4860; same
 * order as v1.11/deploy/vps/hd_ps4_gateway.py). Empty: never delivered (DungeonPatch.pak and JsonDiff.pak are balance
 * patches for a newer build; the v1.11 gateway never sent them either). */
static const char NAMES[] =
    "\0"                    /*  0 DungeonPatch.pak */
    "\0"                    /*  1 JsonDiff.pak */
    "permission.pak\0"      /*  2 */
    "presentation.pak\0"    /*  3 */
    "shop_catalog.bin\0"    /*  4 */
    "happy_card.pak\0"      /*  5 */
    "EventExtra.pak\0"      /*  6 */
    "EventCampaign.pak\0"   /*  7 */
    "event_gacha.pak\0"     /*  8 (label EventTreasure) */
    "event_order.pak\0"     /*  9 */
    "event_bonus.pak\0"     /* 10 */
    "Dictionary.pak\0"      /* 11 */
    "Pic_Top01.jpg\0" "Pic_Top02.jpg\0"
    "Pic_Loading01.jpg\0" "Pic_Loading02.jpg\0" "Pic_Loading03.jpg\0" "Pic_Loading04.jpg\0"
    "Pic_eventEX.jpg\0" "Pic_eventCP.jpg\0"
    "Pic_GameHome01.jpg\0" "Pic_GameHome02.jpg\0" "Pic_GameHome03.jpg\0" "Pic_GameHome04.jpg\0"
    "Pic_GameHome05.jpg\0" "Pic_GameHome06.jpg\0" "Pic_GameHome07.jpg\0" "Pic_GameHome08.jpg\0"
    "Pic_CardMain01.jpg\0" "Pic_CardMain02.jpg\0" "Pic_CardMain03.jpg\0" "Pic_CardMain04.jpg\0"
    "Pic_CardMain05.jpg\0" "Pic_CardMain06.jpg\0" "Pic_CardMain07.jpg\0"
    "Pic_CardPack01.png\0" "Pic_CardPack02.png\0" "Pic_CardPack03.png\0" "Pic_CardPack04.png\0"
    "Pic_CardPack05.png\0" "Pic_CardPack06.png\0" "Pic_CardPack07.png\0"
    "Pic_imageEX01.jpg\0" "Pic_ruleCP.jpg";

#ifndef HD_SERVERDATA
#define HD_SERVERDATA "/download0/serverdata/"
#endif
static const char DIR[] = HD_SERVERDATA;   /* --ps4 build: /data/serverdata/ */

/* Reads a whole file into a new malloc block. Returns its size, or 0 (missing, empty, too big or unreadable). */
static u64 load(const char *path, u8 **out)
{
    int fd = k_open(path, 0, 0);
    if (fd < 0)
        return 0;
    s64 len = k_lseek(fd, 0, 2);
    u8 *buf = 0;
    if (len > 0 && (u64)len <= MAX_FILE && k_lseek(fd, 0, 0) == 0)
        buf = hd_malloc((u64)len);
    s64 got = 0;
    while (buf && got < len) {
        s64 n = k_read(fd, buf + got, (u64)(len - got));
        if (n <= 0)
            break;
        got += n;
    }
    k_close(fd);
    if (!buf)
        return 0;
    if (got != len) {
        hd_free(buf);
        return 0;
    }
    *out = buf;
    return (u64)len;
}

/* In place of the delivery's "has data?" (0x923720) in job step 0x231 (0x9977cd); rdi = the job (r14 there).
 * Returns 1 when at least one slot has data; the job then runs its own states 3, 4 and 5 (state 3 does not download). */
API u32 dl_has_data(u8 *job)
{
    u32 any = 0;
    const char *name = NAMES;
    for (int i = 0; i < SLOTS; i++) {
        u8 *slot = hd_delivery + 0x450 + (u64)i * 0x2b0;
        u32 *state = (u32 *)slot;
        u8 **data = (u8 **)(slot + 8);
        u64 *size = (u64 *)(slot + 0x18);
        const char *next = name;
        while (*next)
            next++;
        next++;
        if (*data && *size) {                 /* loaded on an earlier visit to the title: the same bytes again */
            *state = 1;
            any = 1;
        } else if (*name) {
            char path[64];
            int n = 0;
            for (const char *s = DIR; *s; s++)
                path[n++] = *s;
            for (const char *s = name; *s && n < 63; s++)
                path[n++] = *s;
            path[n] = 0;
            u8 *buf;
            u64 len = load(path, &buf);
            if (len) {
                *data = buf;
                *size = len;
                *state = 1;
                any = 1;
            }
        }
        if (*state != 1)
            *state = 3;                       /* no file: "no change", done with no data and no error. State 0 would
                                                 never be marked done, and state 5 would wait for it forever. */
        name = next;
    }
    (void)job;                                /* the job's own state 4 lets the dispatcher take the pictures (
                                                 setting job byte +0x11 here let it take them before state 3 empties
                                                 the picture table, so pictures went missing) */
    return any;
}

/* The call site: `call dl_entry` with the job in r14. */
__attribute__((naked)) API void dl_entry(void)
{
    __asm__("mov %r14, %rdi\n\tjmp dl_has_data");
}
