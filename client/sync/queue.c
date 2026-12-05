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

void sync_restore_pending(const PlatformConfig *config, const char *title, int32_t user,
                          const char *staging_root)
{
    int verified_https = !config->legacy_tls && !strncmp(config->base_url, "https://", 8);
    // The server permits queue access over private HTTP only with ALLOW_HTTP_RESTORE.
    if ((!verified_https && !protocol_private_http(config->base_url))
        || !platform_savedata_ready_for(user, SAVEDATA_STARTUP_GRACE))
        return;
    RestoreJob job = {0};
    platform_log_checkpoint("Restore: checking queued jobs");
    if (companion_restore_pending(config->base_url, config->api_token, title, (uint32_t)user, &job) != 1)
        return;
    if (!platform_profile_account(user) && !job.account_id[0]) {
        platform_log_checkpoint("Restore: waiting for verified profile Account ID");
        return;
    }
    PlatformQueuedRestore target = {.user = user, .job = &job};
    int status = platform_restore_job(config, &job, title, staging_root, platform_apply_queued_save, &target);
    if (status == RESTORE_RETRY) {
        platform_log_checkpoint("Restore: postponed, queue job remains pending");
        return;
    }
    if (!status)
        platform_savedata_visit_slots(user, NULL, NULL, NULL, 1);
    platform_log_checkpoint("Restore: sending queue acknowledgement");
    int ack = companion_restore_ack(config->base_url, config->api_token, job.id, !status);
    char line[128];
    snprintf(line, sizeof(line), "Restore acknowledgement returned 0x%08x", (unsigned)ack);
    platform_log_checkpoint(line);
    platform_notify(status ? "Cloud Companion restore failed." : "Cloud Companion save restored.");
}
