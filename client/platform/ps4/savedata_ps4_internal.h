#ifndef COMPANION_SAVEDATA_PS4_INTERNAL_H
#define COMPANION_SAVEDATA_PS4_INTERNAL_H

#include "../platform.h"

#include <pthread.h>
#include <orbis/SaveData.h>

#define PS4_SAVE_DATA_NOT_INITIALIZED UINT32_C(0x809f0001)
#define PS4_SAVE_DATA_BUSY UINT32_C(0x809f0003)

typedef struct {
    OrbisSaveDataMountPoint point;
    char path[ORBIS_SAVE_DATA_MOUNT_POINT_DATA_MAXSIZE + 2];
} Ps4SaveMount;

int ps4_load_save_data(void);
void ps4_fill_save_metadata(const Ps4SaveMount *mount, const char *title_id, const char *slot,
                            SfoMetadata *metadata);

int ps4_set_save_metadata(const Ps4SaveMount *mount, const SfoMetadata *incoming);

extern pthread_mutex_t ps4_save_mount_lock;
void ps4_save_log_status(const char *operation, int32_t status);
int ps4_current_user(int32_t *user);
int ps4_read_profile(int32_t user, ConsoleProfile *profile);
int ps4_mount_slot(int32_t user, const char *title_id, const char *slot,
                   const char *fingerprint, int write, Ps4SaveMount *mount);
int ps4_unmount_slot(Ps4SaveMount *mount);

#endif
