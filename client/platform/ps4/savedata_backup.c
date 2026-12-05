#define _POSIX_C_SOURCE 200809L

#include "savedata_ps4_internal.h"
#include "platform_ps4.h"
#include "../../sync/backup.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include <orbis/SaveData.h>
#include <orbis/Sysmodule.h>
#include <orbis/UserService.h>
#include <orbis/libkernel.h>

static int backup_mounted(const PlatformConfig *config, const Ps4SaveMount *mount, const char *title_id,
                          const char *slot, const ConsoleProfile *profile, BackupSpool *spool)
{
    SfoMetadata *metadata = calloc(1, sizeof(*metadata));
    PlatformConfig *mounted = malloc(sizeof(*mounted));
    int status = -1;
    if (metadata && mounted) {
        ps4_fill_save_metadata(mount, title_id, slot, metadata);
        metadata->profile = *profile;
        if (metadata->account_id[0]) {
            ps4_note_profile_account((int32_t)profile->id, metadata->account_id);
            memcpy(metadata->profile.account_id, metadata->account_id, sizeof(metadata->profile.account_id));
        }
        *mounted = *config;
        strcpy(mounted->backup_dir, mount->path);
        platform_log_checkpoint("Packing mounted save before unmount");
        status = platform_prepare_backup(mounted, metadata, spool);
        ps4_save_log_status("Pack mounted save", status);
    }
    free(mounted);
    free(metadata);
    return status;
}

int platform_savedata_backup_title(const PlatformConfig *config, const ConsoleProfile *profile,
                             const char *title_id, const char *slot, const char *fingerprint)
{
    if (pthread_mutex_lock(&ps4_save_mount_lock))
        return -1;
    Ps4SaveMount mount;
    BackupSpool spool = {.fd = -1};
    int status = ps4_mount_slot((int32_t)profile->id, fingerprint ? title_id : NULL, slot, fingerprint, 0, &mount);
    char message[128];
    snprintf(message, sizeof(message), "Save sync user %08x mount %s/%s: 0x%08x",
             (unsigned)profile->id, title_id, slot, (unsigned)status);
    platform_log(message);
    if (!status) {
        status = backup_mounted(config, &mount, title_id, slot, profile, &spool);
        if (ps4_unmount_slot(&mount) < 0) {
            platform_log("SaveData: read-only unmount failed; stopping automatic sync");
            status = -2;
        }
    }
    pthread_mutex_unlock(&ps4_save_mount_lock);
    if (!status) {
        UploadResult result;
        status = platform_upload_backup(config, &spool, &result);
        ps4_save_log_status("Upload after SaveData unmount", status);
        if (status)
            status = -1;
    }
    platform_discard_backup(&spool);
    return status;
}
