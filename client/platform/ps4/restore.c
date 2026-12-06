#define _POSIX_C_SOURCE 200809L

#include "savedata_ps4_internal.h"
#include "platform_ps4.h"
#include "../../sync/restore.h"
#include "../../sync/safety_net.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static const char backup_root[] = COMPANION_DIR "/backup";

static int verify_cross_title_mount(const Ps4SaveMount *mount, const SfoMetadata *incoming,
                                    const char *slot)
{
    char path[64];
    int n = snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", mount->path);
    if (n < 0 || (size_t)n >= sizeof(path))
        return -1;
    SfoMetadata live;
    if (platform_read_save_sfo(path, incoming->title_id, &live) || !live.has_title_id
        || strcmp(live.dir_name, slot) || strcmp(live.account_id, incoming->account_id))
        return -1;
    return 0;
}

static int restore_slot(int32_t user, const char *slot, const char *directory, const char *title_id,
                        const SfoMetadata *incoming)
{
    if (!platform_restore_startup_ready())
        return RESTORE_RETRY;
    char current[10], fingerprint[65];
    int32_t active = -1;
    if (ps4_current_user(&active) || (incoming && user != active))
        return RESTORE_RETRY;
    user = active;
    int cross_title = platform_savedata_current_title(current) || strcmp(current, title_id);
    if (!incoming && (cross_title || !platform_profile_account(user)))
        return -1;
    /* The game sandbox may hide the target catalog. Only SaveData decides access. */
    if (cross_title && platform_savedata_fingerprint(title_id, fingerprint)) {
        platform_log_checkpoint("Restore: local fingerprint for target title unavailable");
        return RESTORE_TARGET_REQUIRED;
    }
    if (pthread_mutex_lock(&ps4_save_mount_lock))
        return -1;
    int status = -1;
    Ps4SaveMount mount;
    if (!mkdir(backup_root, 0700) || errno == EEXIST) {
        platform_log_checkpoint("Restore: requesting write mount");
        int mounted = ps4_mount_slot(user, cross_title ? title_id : NULL, slot,
                                     cross_title ? fingerprint : NULL, cross_title || !incoming ? 1 : 2, &mount);
        if (mounted) {
            ps4_save_log_status("Restore write mount", mounted);
            pthread_mutex_unlock(&ps4_save_mount_lock);
            return (uint32_t)mounted == PS4_SAVE_DATA_NOT_INITIALIZED
                || (uint32_t)mounted == PS4_SAVE_DATA_BUSY ? RESTORE_RETRY
                : cross_title && mounted != -2 ? RESTORE_TARGET_REQUIRED : mounted;
        }
        if (cross_title && verify_cross_title_mount(&mount, incoming, slot)) {
            platform_log_checkpoint("Restore: explicit mount identity not verified; no files written");
            status = ps4_unmount_slot(&mount) < 0 ? -2 : RESTORE_TARGET_REQUIRED;
            pthread_mutex_unlock(&ps4_save_mount_lock);
            return status;
        }
        platform_log_checkpoint("Restore: preparing Safety Net and copying game files");
        status = ps4_safety_net_restore(mount.path, directory, backup_root, (uint32_t)user, title_id, slot);
        ps4_save_log_status("Restore Safety Net", status);
        if (!status && incoming)
            status = ps4_set_save_metadata(&mount, incoming);
        if (!status && incoming)
            status = ps4_restore_save_icon(&mount, directory);
        if (!status)
            status = ps4_verify_restored_payload(directory, mount.path);
        if (status == -2)
            platform_log("SaveData rollback failed; the local Safety Net snapshot is retained.");
        platform_log_checkpoint("Restore: unmounting write slot");
        if (ps4_unmount_slot(&mount) < 0) {
            platform_log("SaveData unmount failed after restore.");
            if (!status)
                status = -1;
        } else if (!status && incoming) {
            ps4_report_restored_icon_cache((uint32_t)user, title_id, slot);
        }
    }
    pthread_mutex_unlock(&ps4_save_mount_lock);
    return status;
}

static int ps4_savedata_restore(const char *slot, const char *directory, const char *title_id)
{
    return restore_slot(-1, slot, directory, title_id, NULL);
}

int platform_apply_cloud_save(void *context, const char *directory, const char *title_id)
{
    const PlatformConfig *config = context;
    return ps4_savedata_restore(config->native_slot, directory, title_id);
}

int platform_apply_queued_save(void *context, const char *directory, const char *title)
{
    PlatformQueuedRestore *target = context;
    int32_t user = -1;
    if (ps4_current_user(&user) || user != target->user)
        return RESTORE_RETRY;
    char path[PLATFORM_PATH_SIZE + 64], expected[17];
    int length = snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", directory);
    uint64_t account = platform_profile_account(user);
    if (length < 0 || (size_t)length >= sizeof(path))
        return -1;
    SfoMetadata *metadata = calloc(1, sizeof(*metadata));
    if (!metadata)
        return -1;
    int status = -1;
    if (account)
        snprintf(expected, sizeof(expected), "%016llx", (unsigned long long)account);
    else
        memcpy(expected, target->job->account_id, sizeof(expected));
    if (!expected[0]) {
        platform_log_checkpoint("Restore: no verified Account ID; leaving job queued");
        status = RESTORE_RETRY;
    } else if (!platform_read_save_sfo(path, title, metadata)
               && ((target->job->save_id && !metadata->account_id[0]) || !strcmp(expected, metadata->account_id))
               && (!metadata->dir_name[0] || !strcmp(metadata->dir_name, target->job->slot))) {
        platform_log_checkpoint(account ? "Restore: package matches the mounted profile identity"
                                            : "Restore: package matches registered account for foreground profile");
        status = restore_slot(user, target->job->slot, directory, metadata->title_id, metadata);
    } else {
        platform_log_checkpoint("Restore: package metadata or profile does not match the requested slot");
    }
    free(metadata);
    return status;
}

int platform_savedata_restore_ready(int32_t user)
{
    return platform_restore_startup_ready() && platform_profile_account(user) != 0;
}
