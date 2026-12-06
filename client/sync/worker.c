#define _POSIX_C_SOURCE 200809L

#include "worker.h"
#include "prx_update.h"
#include "../core/version.h"
#include "../platform/prx_update.h"
#include "backup.h"
#include "queue.h"
#include "key_transfer.h"
#include "scan.h"
#include "save_schedule.h"
#include "../core/crypto.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    WORKER_STARTUP_DELAY = 15,
    SYNC_INTERVAL_SECONDS = 15,
    SAVE_SCAN_INTERVAL_SECONDS = 60,
    RECOVERY_KEY_PROBE_SECONDS = 60,
};

static int write_restore_marker(void *context, FILE *output)
{
    (void)context;
    return fputs("restore cooldown\n", output) == EOF ? -1 : 0;
}

static void resume_backup_delay(const char *marker, struct timespec *next_scan)
{
    struct stat info;
    if (platform_lstat(marker, &info) || !S_ISREG(info.st_mode) || platform_monotonic(next_scan))
        return;
    time_t now = time(NULL);
    next_scan->tv_sec += now == (time_t)-1 ? BACKUP_AFTER_RESTORE_SECONDS
        : sync_backup_cooldown_remaining(now, info.st_mtim.tv_sec);
}

static int wait_tick(const atomic_bool *stopping, unsigned seconds, WorkerLock *lock)
{
    struct timespec deadline, now;
    if (platform_monotonic(&deadline))
        return 0;
    deadline.tv_sec += (time_t)seconds;
    while (!atomic_load(stopping)) {
        if (worker_lock_heartbeat(lock)) {
            platform_log("Could not refresh worker heartbeat");
            break;
        }
        if (platform_monotonic(&now))
            return 0;
        if (now.tv_sec > deadline.tv_sec
            || (now.tv_sec == deadline.tv_sec && now.tv_nsec >= deadline.tv_nsec))
            return 1;
        platform_sleep_ms(100);
    }
    return 0;
}

static int pair_console(const char *config_path, PlatformConfig *config, const atomic_bool *stopping, WorkerLock *lock)
{
    Pairing pairing;
    platform_log("Requesting Telegram pairing");
    if (companion_begin(config->base_url, "PS4", &pairing)) {
        platform_log("Pairing request failed");
        platform_notify("Cloud Companion: pairing request failed. Check companion.log.");
        return -1;
    }

    char message[64];
    snprintf(message, sizeof(message), "Cloud Companion: Telegram pairing code %s", pairing.code);
    platform_notify(message);
    platform_log("Waiting for Telegram pairing confirmation");
    while (wait_tick(stopping, config->poll_interval ? config->poll_interval : 2, lock)) {
        PollStatus status = companion_poll(config->base_url, &pairing, config->api_token);
        if (status == POLL_INVALID)
            platform_log("Pairing poll failed");
        if (status == POLL_EXPIRED) {
            platform_log("Pairing code expired");
            platform_notify("Cloud Companion pairing code expired");
            return -1;
        }
        if (status == POLL_LINKED) {
            if (platform_write_config(config_path, config)) {
                platform_log("Could not save pairing token");
                platform_notify("Cloud Companion: could not save pairing credentials.");
                return -1;
            }
            platform_log("Telegram pairing complete");
            return 0;
        }
    }
    return -1;
}

static int restore_configured_save(const char *config_path, const char *staging_root, PlatformConfig *config)
{
    const char *value = config->restore_save_id;
    if (strspn(value, "0123456789") != strlen(value)) {
        platform_log("restore_save_id must be a numeric save ID.");
        return -1;
    }
    errno = 0;
    uint64_t id = strtoull(value, NULL, 10);
    if (errno || !id || id > INT64_MAX) {
        platform_log("restore_save_id is outside the supported range.");
        return -1;
    }
    config->restore_save_id[0] = '\0';
    if (platform_write_config(config_path, config)) {
        platform_log("Could not clear one-time restore request; restore was skipped.");
        return -1;
    }
    if (sync_cloud_restore(config, id, staging_root)) {
        platform_log("Configured restore failed");
        return -1;
    }
    platform_log("Configured restore completed");
    return 0;
}

static int prepare_save_key(const char *config_path, PlatformConfig *config)
{
    if (config->save_key[0])
        return strlen(config->save_key) == 64
            && strspn(config->save_key, "0123456789abcdefABCDEF") == 64 ? 0 : -1;
    uint8_t key[PS4CS_KEY_SIZE];
    platform_log_checkpoint("Generating local backup encryption key");
    if (platform_random(key, sizeof(key)))
        return -1;
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof(key); ++i) {
        config->save_key[i * 2] = hex[key[i] >> 4];
        config->save_key[i * 2 + 1] = hex[key[i] & 15];
        ((volatile uint8_t *)key)[i] = 0;
    }
    config->save_key[64] = '\0';
    platform_log_checkpoint("Saving local backup encryption key in config.ini");
    if (platform_write_config(config_path, config)) {
        memset(config->save_key, 0, sizeof(config->save_key));
        return -1;
    }
    platform_log_checkpoint("Generated and saved local backup encryption key");
    return 0;
}

static void monitor_saves(const char *config_path, const char *staging_root, const char *state_path,
                          PlatformConfig *config, const atomic_bool *stopping, WorkerLock *lock)
{
    if (platform_config_missing(config_path)) {
        if (platform_create_config(config_path)) {
            platform_log("Could not create config.ini");
        } else {
            platform_log("Created config.ini template. Set base_url and relaunch the game.");
        }
        return;
    }
    if (platform_read_config(config_path, config)) {
        platform_log("Could not read config.ini");
        return;
    }
    int migration = platform_config_migrate(config_path, config);
    if (migration < 0) {
        platform_log_checkpoint("Config migration stopped: could not preserve the saved key or update config.ini");
        return;
    }
    if (migration)
        platform_log_checkpoint("Config migration complete; original backup key preserved");
    if ((strncmp(config->base_url, "http://", 7) && strncmp(config->base_url, "https://", 8))
        || !strcmp(config->base_url, CONFIG_EXAMPLE_URL)
        || !strcmp(config->base_url, "http://192.168.1.X:8010")) {
        platform_log("Set a valid HTTP or HTTPS base_url in config.ini");
        return;
    }
    platform_set_legacy_tls(config->legacy_tls);
    if (config->legacy_tls)
        platform_log("Legacy TLS enabled for this session");
    if (protocol_token_valid(config->api_token)) {
        platform_log("Using saved pairing credentials");
    } else if (pair_console(config_path, config, stopping, lock)) {
        return;
    }

    int reception = sync_receive_recovery_key(config, config_path, state_path);
    if (reception < 0) {
        platform_log("Recovery key transfer unfinished");
        platform_notify("Cloud Companion: key transfer unfinished. Relaunch the game to retry.");
        return;
    }
    if (reception > 0) {
        platform_log("Recovery key installed");
    }

    const int sync_configured = !prepare_save_key(config_path, config);
    if (!sync_configured) {
        platform_log("Save sync paused: backup key is invalid or could not be saved");
        platform_notify("Cloud Companion: backup key setup failed. Check companion.log.");
    }

    if (config->text_dump[0] && !atomic_load(stopping))
        platform_port_configured_dump(config);

    ConsoleProfile *rosters = calloc(2 * CONSOLE_PROFILE_LIMIT, sizeof(*rosters));
    if (!rosters) {
        platform_log("Could not allocate profile discovery buffers");
        return;
    }
    ConsoleProfile *previous = rosters;
    ConsoleProfile *profiles = rosters + CONSOLE_PROFILE_LIMIT;
    size_t previous_count = SIZE_MAX;
    int registration_pending = 1, scan_report_pending = 1, sync_halted = 0;
    int announced_queue_ready = 0, prx_update_attempted = 0;
    int configured_restore_attempted = 0, folder_backup_attempted = 0;
    char title_id[10];
    const int known_title = !platform_savedata_current_title(title_id);
    time_t next_key_probe = 0;
    struct timespec next_scan = {0}, last_mount = {0};
    char restore_marker[PLATFORM_PATH_SIZE + 32];
    int marker_length = snprintf(restore_marker, sizeof(restore_marker), "%s/restore.cooldown", staging_root);
    if (marker_length < 0 || (size_t)marker_length >= sizeof(restore_marker)) {
        free(rosters);
        return;
    }
    resume_backup_delay(restore_marker, &next_scan);
    while (!atomic_load(stopping)) {
        if (worker_lock_heartbeat(lock)) {
            platform_log("Could not refresh worker heartbeat");
            break;
        }
        struct timespec now;
        if (sync_configured && !platform_monotonic(&now) && now.tv_sec >= next_key_probe) {
            next_key_probe = now.tv_sec + RECOVERY_KEY_PROBE_SECONDS;
            companion_backup_recovery_key(config);
        }
        memset(profiles, 0, CONSOLE_PROFILE_LIMIT * sizeof(*profiles));
        size_t count = platform_savedata_profiles(profiles);
        int changed = count != previous_count;
        for (size_t i = 0; !changed && i < count; ++i)
            changed = profiles[i].id != previous[i].id || strcmp(profiles[i].name, previous[i].name)
                || strcmp(profiles[i].account_id, previous[i].account_id);
        if (changed) {
            for (size_t i = 0; i < count; ++i) {
                char message[112];
                snprintf(message, sizeof(message), "PS4 profile userId=%08x userName=%s",
                         (unsigned)profiles[i].id, profiles[i].name);
                platform_log(message);
            }
            memcpy(previous, profiles, CONSOLE_PROFILE_LIMIT * sizeof(*profiles));
            previous_count = count;
            registration_pending = 1;
            scan_report_pending = 1;
        }
        int32_t foreground;
        int have_foreground = !platform_savedata_foreground_user(&foreground);
        int network_ready = !sync_halted && !atomic_load(stopping) && (!known_title || have_foreground);
        if (!prx_update_attempted && !atomic_load(stopping) && platform_restore_startup_ready())
            prx_update_attempted = sync_prx_update(config);
        int restore_attempted = 0;
        if (have_foreground && network_ready && platform_restore_startup_ready()) {
            if (!announced_queue_ready) {
                platform_log_checkpoint("Restore: 30-second PRX startup window elapsed");
                announced_queue_ready = 1;
            }
            if (known_title && config->restore_save_id[0]) {
                if (!configured_restore_attempted && platform_savedata_restore_ready(foreground)) {
                    configured_restore_attempted = 1;
                    restore_attempted = 1;
                    if (restore_configured_save(config_path, staging_root, config))
                        platform_notify("Cloud Companion restore failed.");
                }
            } else {
                restore_attempted = sync_restore_pending(config, known_title ? title_id : NULL, foreground, staging_root);
            }
        }
        if (count && registration_pending && network_ready && !atomic_load(stopping)) {
            int status = companion_register_profiles(config->base_url, config->api_token, profiles, count);
            char message[96];
            snprintf(message, sizeof(message), "Profile registration: %zu profiles, HTTP %d", count, status);
            platform_log(message);
            registration_pending = status != 204;
        }
        if (restore_attempted) {
            if (platform_monotonic(&now))
                break;
            sync_delay_backups(&next_scan, &now);
            if (platform_publish_text(restore_marker, ".XXXXXX", 0, write_restore_marker, NULL))
                platform_log_checkpoint("Restore: cooldown active; could not persist it for the next launch");
            platform_log_checkpoint("Restore: deferring backup mounts for at least 90 seconds");
        }
        if (sync_configured && network_ready && count && !platform_monotonic(&now)
            && sync_backup_ready(&now, &next_scan, platform_savedata_startup_elapsed(BACKUP_STARTUP_SECONDS),
                                 restore_attempted)) {
            next_scan = now;
            next_scan.tv_sec += SAVE_SCAN_INTERVAL_SECONDS;
            if (!folder_backup_attempted && !config->restore_save_id[0]
                && config->backup_dir[0] && !config->native_slot[0] && !atomic_load(stopping)) {
                folder_backup_attempted = 1;
                UploadResult result;
                int status = platform_backup(config, &result);
                platform_log(status ? "Startup folder backup failed" : "Startup folder backup uploaded");
            }
            for (size_t i = 0; !sync_halted && i < count && !atomic_load(stopping); ++i)
                sync_halted = sync_scan_profile(config, state_path, &profiles[i], stopping,
                                                scan_report_pending, &last_mount) == -2;
            scan_report_pending = 0;
        }
        if (!wait_tick(stopping, SYNC_INTERVAL_SECONDS, lock))
            break;
    }
    free(rosters);
}

void sync_worker_run(const char *config_path, const char *staging_root, const char *state_path,
                     PlatformConfig *config, const atomic_bool *stopping, WorkerLock *lock)
{
    platform_log_checkpoint("Worker deferring startup I/O for 15 seconds");
    if (wait_tick(stopping, WORKER_STARTUP_DELAY, lock)) {
        platform_log("Cloud Companion v" CLIENT_VERSION);
        if (platform_prx_cleanup(COMPANION_PRX_PATH))
            platform_log("Could not clean up PRX update files");
        monitor_saves(config_path, staging_root, state_path, config, stopping, lock);
    }
}
