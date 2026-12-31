/* Movies at real-time speed in shadPS4.

   The movie update 0xc55110 runs once per game frame. It takes one audio frame from the movie player
   (sceAvPlayerGetAudioData at 0xc55147) and throws it away: the movie's sound is a Wwise event (Play_TLlogo_sound,
   ...; table 0x280eea0). Then it asks for a new video frame (sceAvPlayerGetVideoDataEx at 0xc55157, into the
   player +0x30e8). shadPS4's AvPlayer clock is the last audio timestamp taken + the time since it was taken, so one
   1024-sample frame (21.3 ms at 48 kHz) per game frame played the video at 1.3x at 60 fps and 2x at 100 fps; the
   early movie end posted the Stop_ event and cut the logo sound.

   mv_audio keeps shadPS4's clock a little ahead of real time since the movie started (audio frames taken until the
   last one is LEAD ms ahead), and mv_video asks for the next video frame only once real time has reached its
   timestamp (the last frame's timestamp + the step between the last two). So real time alone decides when each
   frame shows: a 30 fps movie at 60 Hz holds every frame for two vblanks. Taking audio only when due
   left shadPS4's clock up to a game frame off, changing at every audio frame, so frames near a vblank showed for
   one or three vblanks: jitter.

   State (hd_state = 0x5d3fe00): +0x20 movie start (ms), +0x24 last call (ms), +0x68 timestamp of the last audio
   frame taken (ms, NONE = none yet), +0x6c low half of the player handle, +0x2e byte: no video frame yet in this
   movie, +0x62 u16: step between the last two video frames (ms, 0 = unknown). A new player, or more than half a
   second between calls, starts a new movie. */
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned short u16;

struct timespec_ { long sec; long nsec; };
#define HID __attribute__((visibility("hidden")))
extern int clk_gettime(int id, struct timespec_ *t) HID;  /* clock_gettime import */
extern int av_audio(u64 handle, unsigned char *info) HID; /* sceAvPlayerGetAudioData import */
extern int av_video(u64 handle, unsigned char *info) HID; /* sceAvPlayerGetVideoDataEx import */
extern unsigned char hd_state[] HID;

#define CLOCK_MONOTONIC 4
#define NONE 0xffffffffu
#define LEAD 50
#define AT(off) (*(volatile u32 *)(hd_state + (off)))
#define AT16(off) (*(volatile u16 *)(hd_state + (off)))
#define AT8(off) (*(volatile unsigned char *)(hd_state + (off)))
#define TS(info) (*(u64 *)((info) + 0x10))     /* AvPlayerFrameInfo(Ex).timestamp (ms) */

static u32 now_ms(void)
{
    struct timespec_ t;
    clk_gettime(CLOCK_MONOTONIC, &t);
    return (u32)(t.sec * 1000 + t.nsec / 1000000);
}

__attribute__((visibility("default"))) int mv_audio(u64 handle, unsigned char *info)
{
    u32 now = now_ms();
    if (AT(0x6c) != (u32)handle || AT(0x20) == 0 || now - AT(0x24) > 500) {
        AT(0x20) = now ? now : 1;
        AT(0x68) = NONE;
        AT(0x6c) = (u32)handle;
        AT8(0x2e) = 1;
        AT16(0x62) = 0;
    }
    AT(0x24) = now;
    u32 real = now - AT(0x20);
    int r = 0;
    for (int n = 0; n < 8 && (AT(0x68) == NONE || AT(0x68) <= real + LEAD); n++) {
        r = av_audio(handle, info);
        if (!(r & 0xff))
            break;                      /* nothing decoded yet */
        AT(0x68) = (u32)TS(info);
    }
    return r;                           /* the caller ignores the result */
}

__attribute__((visibility("default"))) int mv_video(u64 handle, unsigned char *info)
{
    u32 real = now_ms() - AT(0x20);     /* mv_audio ran first in this update */
    u32 last = (u32)TS(info);           /* the frame shown now (stale before this movie's first) */
    if (!AT8(0x2e) && AT16(0x62) && real + 1 < last + AT16(0x62))
        return 0;                       /* next frame not due: keep showing this one */
    int r = av_video(handle, info);
    if (r & 0xff) {
        u32 step = (u32)TS(info) - last;
        if (!AT8(0x2e) && step > 0 && step < 200)
            AT16(0x62) = (u16)step;
        AT8(0x2e) = 0;
    }
    return r;
}
