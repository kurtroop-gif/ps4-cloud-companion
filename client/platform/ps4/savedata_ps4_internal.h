#ifndef COMPANION_SAVEDATA_PS4_INTERNAL_H
#define COMPANION_SAVEDATA_PS4_INTERNAL_H

#include "../platform.h"

#include <pthread.h>
#include <orbis/SaveData.h>

#define PS4_SAVE_DATA_NOT_INITIALIZED UINT32_C(0x809f0001)
#define PS4_SAVE_DATA_BUSY UINT32_C(0x809f0003)

typedef struct {
    int32_t (*mount)(OrbisSaveDataMount *, OrbisSaveDataMountResult *);
    int32_t (*mount2)(const OrbisSaveDataMount2 *, OrbisSaveDataMountResult *);
    int32_t (*unmount)(OrbisSaveDataMountPoint *);
    int32_t (*get_param)(const OrbisSaveDataMountPoint *, uint32_t, void *, size_t, size_t *);
    int32_t (*set_param)(const OrbisSaveDataMountPoint *, uint32_t, void *, size_t);
    int32_t (*save_icon)(const OrbisSaveDataMountPoint *, const OrbisSaveDataIcon *);
} Ps4SaveDataApi;

typedef struct {
    Ps4SaveDataApi api;
    OrbisSaveDataMountPoint point;
    char path[ORBIS_SAVE_DATA_MOUNT_POINT_DATA_MAXSIZE + 2];
} Ps4SaveMount;

int32_t ps4_resolve_save_data(Ps4SaveDataApi *api);
void ps4_fill_save_metadata(const Ps4SaveMount *mount, const char *title_id, const char *slot,
                            SfoMetadata *metadata);

int ps4_safety_net_restore(const char *mounted, const char *incoming, const char *backup_root,
                           uint32_t user, const char *title_id, const char *slot);
int ps4_verify_restored_payload(const char *incoming, const char *mounted);
int ps4_restore_save_icon(const Ps4SaveMount *mount, const char *incoming);
void ps4_report_restored_icon_cache(uint32_t user, const char *title, const char *slot);
int ps4_set_save_metadata(const Ps4SaveMount *mount, const SfoMetadata *incoming);

extern pthread_mutex_t ps4_save_mount_lock;
void ps4_save_log_status(const char *operation, int32_t status);
int ps4_current_user(int32_t *user);
void ps4_note_profile_account(int32_t user, const char *text);
int ps4_mount_slot(int32_t user, const char *title_id, const char *slot,
                   const char *fingerprint, int write, Ps4SaveMount *mount);
int ps4_unmount_slot(Ps4SaveMount *mount);

#endif
