#include "queue.h"
#include "restore.h"
#include "../net/companion.h"

#include <stdio.h>
#include <string.h>

int sync_cloud_restore(const PlatformConfig *config, uint64_t save_id, const char *staging_root)
{
    char current[10];
    if (!config->native_slot[0] || config->legacy_tls || strncmp(config->base_url, "https://", 8)
        || platform_savedata_current_title(current))
        return -1;
    // PS4CS v1 detects corruption but depends on verified HTTPS for transport integrity.
    return platform_restore_from_cloud(config, save_id, current, staging_root,
                                       platform_apply_cloud_save, (void *)config);
}

static int apply_pending(const PlatformConfig *config, const RestoreJob *job, int32_t user,
                         const char *staging_root)
{
    if (!platform_profile_account(user) && !job->account_id[0]) {
        platform_log_checkpoint("Restore: waiting for verified profile Account ID");
        return 0;
    }
    PlatformQueuedRestore target = {.user = user, .job = job};
    int status = platform_restore_job(config, job, staging_root, platform_apply_queued_save, &target);
    if (status == RESTORE_TARGET_REQUIRED) {
        static uint64_t notified_job;
        if (notified_job != job->id) {
            char message[120];
            snprintf(message, sizeof(message), "Cloud Companion: start %s to restore this save.", job->title_id);
            platform_notify(message);
            notified_job = job->id;
        }
        platform_log_checkpoint("Restore: start target game to complete the pending job");
        return RESTORE_TARGET_REQUIRED;
    }
    if (status == RESTORE_RETRY) {
        platform_log_checkpoint("Restore: postponed, queue job remains pending");
        return 1;
    }
    platform_log_checkpoint("Restore: sending queue acknowledgement");
    int ack = companion_restore_ack(config->base_url, config->api_token, job->id, !status);
    char line[128];
    snprintf(line, sizeof(line), "Restore acknowledgement returned 0x%08x", (unsigned)ack);
    platform_log_checkpoint(line);
    platform_notify(status ? "Cloud Companion restore failed." : "SaveData written. Reopen the game save menu.");
    return 1;
}

int sync_restore_pending(const PlatformConfig *config, const char *running_title, int32_t user,
                         const char *staging_root)
{
    int verified_https = !config->legacy_tls && !strncmp(config->base_url, "https://", 8);
    if (user <= 0 || (!verified_https && !protocol_private_http(config->base_url))
        || !platform_restore_startup_ready())
        return 0;

    RestoreJob job = {0};
    platform_log_checkpoint("Restore: checking queued jobs for foreground profile");
    int pending = companion_restore_pending(config->base_url, config->api_token, NULL, (uint32_t)user, &job);
    int attempted = 0;
    if (pending == 1) {
        int status = apply_pending(config, &job, user, staging_root);
        if (status != RESTORE_TARGET_REQUIRED)
            return status;
        attempted = 1;
    }
    // An inaccessible foreign slot must not block work for the game actually running.
    if ((attempted || pending < 0) && running_title
        && companion_restore_pending(config->base_url, config->api_token, running_title, (uint32_t)user, &job) == 1)
        return apply_pending(config, &job, user, staging_root) != 0 || attempted;
    return attempted;
}
