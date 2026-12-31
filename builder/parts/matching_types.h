/* libSceNpMatching2 structures as Happy Dungeons v1.15 uses them (shadPS4 src/core/libraries/np/np_types2.h), shared
 * by offline_matching_server.c (the lobby without a server) and online_lobby_client.c (the lobby with one). */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef int s32;
typedef long long s64;

typedef void (*ctx_cb_t)(u16 ctx, u16 event, u8 cause, s32 err, void *arg);
typedef void (*req_cb_t)(u16 ctx, u32 req, u16 event, s32 err, const void *data, void *arg);
typedef void (*room_cb_t)(u16 ctx, u64 room, u16 event, const void *data, void *arg);

typedef struct { void *cb; void *arg; u32 timeout; u16 appId; u8 pad[2]; } ReqOpt;
typedef struct { u16 id; u8 pad[6]; const u8 *data; u64 size; } BinAttr;
typedef struct { u8 data[8]; } GroupLabel;
typedef struct { u32 slots; u8 hasLabel; GroupLabel label; u8 hasPassword; u8 pad[2]; } GroupConfig;
typedef struct { u8 id; u8 hasPasswd; u8 hasLabel; u8 pad; GroupLabel label; u32 slots; u32 groupMembers; } RoomGroup;
typedef struct { char data[16]; char term; char dummy[3]; } OnlineId;
typedef struct { OnlineId handle; u8 opt[8]; u8 reserved[8]; } NpId;
typedef struct { u64 accountId; s32 platform; u8 pad[4]; } PeerAddressA;
typedef struct { u32 start, total, results; u8 pad[4]; } Range;
typedef struct { u16 id; u8 pad[2]; u32 num; } IntAttr;
typedef struct { u8 id; u8 hasPasswd; u8 pad[2]; u32 slots; u32 groupMembers; } RoomGroupInfo;

typedef struct World {
    struct World *next;
    u32 worldId, lobbiesNum, maxLobbyMembersNum, lobbyMembersNum, roomsNum, roomMembersNum;
    u8 pad[3];
} World;
typedef struct { World *world; u64 worldNum; } WorldListResponse;

typedef struct { u64 tick; u16 memberId; u8 pad[6]; BinAttr bin; } RoomBinAttrInternal;
typedef struct { u64 tick; BinAttr bin; } MemberBinAttrInternal;

typedef struct {
    u16 publicSlots, privateSlots, openPublicSlots, openPrivateSlots, maxSlot, serverId;
    u32 worldId;
    u64 lobbyId, roomId, passwdSlotMask, joinedSlotMask;
    RoomGroup *roomGroup;
    u64 roomGroups;
    u32 flags;
    u8 pad[4];
    RoomBinAttrInternal *internalBinAttr;
    u64 internalBinAttrs;
} RoomDataInternal;

typedef struct MemberA {
    struct MemberA *next;
    u64 joinTick;
    PeerAddressA user;
    OnlineId onlineId;
    u8 pad[4];
    u16 memberId;
    u8 teamId, natType;
    u32 flags;
    RoomGroup *roomGroup;
    MemberBinAttrInternal *bin;
    u64 bins;
} MemberA;

typedef struct Member {
    struct Member *next;
    u64 joinDate;
    NpId npId;
    u8 pad[4];
    u16 memberId;
    u8 teamId, natType;
    u32 flags;
    RoomGroup *roomGroup;
    MemberBinAttrInternal *bin;
    u64 bins;
} Member;

typedef struct { RoomDataInternal *roomData; MemberA *members; u64 membersNum; MemberA *me, *owner; } JoinResponseA;
typedef struct { RoomDataInternal *roomData; Member *members; u64 membersNum; Member *me, *owner; } JoinResponse;
typedef struct { Range range; void *rooms; } SearchResponse;
typedef struct { void *list; u64 num; } ListResponse;
typedef struct { u64 roomId; } LeaveResponse;
typedef struct { void *member; } MemberResponse;

typedef struct {   /* sceNpMatching2CreateJoinRoomRequestA */
    u16 maxSlot; u8 teamId; u8 pad[5];
    u32 flags, worldId;
    u64 lobbyId;
    void *roomPasswd;
    u64 *passwdSlotMask;
    GroupConfig *groupConfig; u64 groupConfigs;
    GroupLabel *joinGroupLabel;
    void *allowedUser; u64 allowedUsers;
    void *blockedUser; u64 blockedUsers;
    BinAttr *internalBinAttr; u64 internalBinAttrs;
    IntAttr *extSearchInt; u64 extSearchInts;
    BinAttr *extSearchBin; u64 extSearchBins;
    BinAttr *extBin; u64 extBins;
    BinAttr *memberBin; u64 memberBins;
    void *signalingParam;
} CreateJoinRequestA;

typedef struct {
    u64 roomId; const void *passwd; const GroupLabel *label; const BinAttr *bin; u64 bins;
    u8 optData[24]; u8 teamId; u8 pad[3]; u32 flags; const void *blocked; u64 blockeds;
} JoinRequest;
typedef struct { s32 option; u32 worldId; u64 lobbyId; u32 rangeStart, rangeMax; } SearchRequest;
typedef struct { u64 roomId; u32 flagFilter, flagAttr; BinAttr *bin; u64 bins; } SetRoomInternalRequest;
typedef struct { u64 roomId; u16 memberId; u8 teamId; u8 pad[5]; u32 flagFilter, flagAttr; BinAttr *bin; u64 bins; } SetMemberInternalRequest;
typedef struct { u64 roomId; u16 memberId; } GetMemberInternalRequest;
typedef struct { u64 roomId; } RoomIdRequest;
typedef struct { const u64 *roomId; u64 roomIds; const u16 *attrId; u64 attrIds; } ExtListRequest;

typedef struct RoomExtA {
    struct RoomExtA *next;
    u16 maxSlot, curMembers;
    u32 flags;
    u16 serverId; u8 pad[2];
    u32 worldId;
    u64 lobbyId, roomId, passwdSlotMask, joinedSlotMask;
    u16 publicSlots, privateSlots, openPublicSlots, openPrivateSlots;
    PeerAddressA owner;
    OnlineId ownerOnlineId;
    RoomGroupInfo *roomGroup; u64 roomGroups;
    IntAttr *extSearchInt; u64 extSearchInts;
    BinAttr *extSearchBin; u64 extSearchBins;
    BinAttr *extBin; u64 extBins;
} RoomExtA;
typedef struct { RoomExtA *room; u64 rooms; } ExtListResponseA;
_Static_assert(sizeof(IntAttr) == 8 && sizeof(RoomGroupInfo) == 12, "np_types2.h layout");
_Static_assert(__builtin_offsetof(RoomExtA, owner) == 64 && __builtin_offsetof(RoomExtA, roomGroup) == 104
               && sizeof(RoomExtA) == 168, "OrbisNpMatching2RoomDataExternalA layout");

#define CONTEXTS 8                               /* one for each user of the console */

/* the start of offline_matching_server.c's own state (G, pointer at hd_state + 0x70): the callbacks the game registered, which
   online_lobby_client.c uses too */
typedef struct {
    volatile s32 lock;
    u32 next_req;
    u64 next_room;
    u64 tick;
    void *ctx_cb, *ctx_arg, *def_cb, *def_arg, *room_cb, *room_arg, *sig_cb, *sig_arg;
    s32 user[CONTEXTS];                          /* whose context 1, 2 ... is; 0 = free */
} LobbyHead;
