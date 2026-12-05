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
                          const char *slot, const ConsoleProfile *profile, UploadResult *result)
{
    SfoMetadata *metadata = calloc(1, sizeof(*metadata));
    PlatformConfig *mounted = malloc(sizeof(*mounted));
    int status = -1;
    if (metadata && mounted) {
        ps4_fill_save_metadata(mount, title_id, slot, metadata);
        if (profile)
            metadata->profile = *profile;
        *mounted = *config;
        strcpy(mounted->backup_dir, mount->path);
        platform_log_checkpoint("Packing and uploading mounted save");
        status = platform_backup_with_metadata(mounted, metadata, result);
        ps4_save_log_status("Pack and upload", status);
    }
    free(mounted);
    free(metadata);
    return status;
}

int platform_savedata_backup(const PlatformConfig *config, UploadResult *result)
{
    char title_id[10];
    if (platform_savedata_current_title(title_id) || pthread_mutex_lock(&ps4_save_mount_lock))
        return -1;
    int status = -1;
    Ps4SaveMount mount;
    int32_t user = -1;
    ConsoleProfile profile = {0};
    int have_profile = !ps4_current_user(&user) && !ps4_read_profile(user, &profile);
    if (!ps4_mount_slot(user, NULL, config->native_slot, NULL, 0, &mount)) {
        status = backup_mounted(config, &mount, title_id, config->native_slot,
                                have_profile ? &profile : NULL, result);
        if (ps4_unmount_slot(&mount) < 0) {
            platform_log("SaveData unmount failed.");
            status = -1;
        }
    }
    pthread_mutex_unlock(&ps4_save_mount_lock);
    return status;
}

int platform_savedata_backup_title(const PlatformConfig *config, const ConsoleProfile *profile,
                             const char *title_id, const char *slot, const char *fingerprint)
{
    if (pthread_mutex_lock(&ps4_save_mount_lock))
        return -1;
    Ps4SaveMount mount;
    int status = ps4_mount_slot((int32_t)profile->id, fingerprint ? title_id : NULL, slot, fingerprint, 0, &mount);
    char message[128];
    snprintf(message, sizeof(message), "Save sync user %08x mount %s/%s: 0x%08x",
             (unsigned)profile->id, title_id, slot, (unsigned)status);
    platform_log(message);
    if (!status) {
        UploadResult result;
        status = backup_mounted(config, &mount, title_id, slot, profile, &result);
        if (ps4_unmount_slot(&mount) < 0) {
            platform_log("SaveData: read-only unmount failed; stopping automatic sync");
            status = -2;
        }
    }
    pthread_mutex_unlock(&ps4_save_mount_lock);
    return status;
}
