#define _POSIX_C_SOURCE 200809L

#include "worker.h"
#include "backup.h"
#include "queue.h"
#include "key_transfer.h"
#include "scan.h"
#include "../core/crypto.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    WORKER_STARTUP_DELAY = 15,
    SAVEDATA_RETRY_SECONDS = 3,
    SYNC_INTERVAL_SECONDS = 15,
    SAVE_SCAN_INTERVAL_SECONDS = 60,
    RECOVERY_KEY_PROBE_SECONDS = 60,
};

static int wait_tick(const atomic_bool *stopping, unsigned seconds)
{
    struct timespec deadline, now;
    if (platform_monotonic(&deadline))
        return 0;
    deadline.tv_sec += (time_t)seconds;
    while (!atomic_load(stopping)) {
        if (platform_monotonic(&now))
            return 0;
        if (now.tv_sec > deadline.tv_sec
            || (now.tv_sec == deadline.tv_sec && now.tv_nsec >= deadline.tv_nsec))
            return 1;
        platform_sleep_ms(100);
    }
    return 0;
}

static int pair_console(const char *config_path, PlatformConfig *config, const atomic_bool *stopping)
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
    while (wait_tick(stopping, config->poll_interval ? config->poll_interval : 2)) {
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
                          PlatformConfig *config, const atomic_bool *stopping)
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
    } else if (pair_console(config_path, config, stopping)) {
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

    if (!config->restore_save_id[0] && (config->backup_dir[0] || config->native_slot[0])
        && !atomic_load(stopping)) {
        UploadResult result;
        int status = config->native_slot[0] ? platform_savedata_backup(config, &result)
                                           : platform_backup(config, &result);
        char message[96];
        snprintf(message, sizeof(message), "Startup backup %s (status %d)",
                 status ? "failed" : "uploaded", status);
        platform_log(message);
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
    int announced_queue_ready = 0;
    int configured_restore_attempted = 0;
    char title_id[10];
    const int known_title = !platform_savedata_current_title(title_id);
    time_t next_key_probe = 0;
    struct timespec next_scan = {0};
    while (!atomic_load(stopping)) {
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
        int32_t foreground = -1;
        if (known_title && !sync_halted && !atomic_load(stopping))
            sync_halted = platform_savedata_probe_account(title_id, &foreground) == -2;
        if (!sync_halted && platform_savedata_ready_for(foreground, 0)
            && !platform_savedata_ready_for(foreground, SAVEDATA_STARTUP_GRACE)) {
            platform_log_checkpoint("Restore: waiting within current worker cycle for SaveData startup grace");
            int grace_wait_complete = 1;
            while (platform_savedata_ready_for(foreground, 0)
                   && !platform_savedata_ready_for(foreground, SAVEDATA_STARTUP_GRACE)) {
                if (!wait_tick(stopping, 1)) {
                    grace_wait_complete = 0;
                    break;
                }
            }
            if (!grace_wait_complete)
                break;
        }
        int network_ready = !sync_halted && !atomic_load(stopping)
            && (!known_title || platform_savedata_ready_for(foreground, SAVEDATA_STARTUP_GRACE));
        if (known_title && network_ready) {
            if (!announced_queue_ready) {
                platform_log_checkpoint("Restore: startup grace elapsed for foreground profile");
                announced_queue_ready = 1;
            }
            if (config->restore_save_id[0]) {
                if (!configured_restore_attempted && platform_savedata_restore_ready(foreground)) {
                    configured_restore_attempted = 1;
                    if (restore_configured_save(config_path, staging_root, config))
                        platform_notify("Cloud Companion restore failed.");
                }
            } else {
                sync_restore_pending(config, title_id, foreground, staging_root);
            }
        }
        if (count && registration_pending && network_ready && !atomic_load(stopping)) {
            int status = companion_register_profiles(config->base_url, config->api_token, profiles, count);
            char message[96];
            snprintf(message, sizeof(message), "Profile registration: %zu profiles, HTTP %d", count, status);
            platform_log(message);
            registration_pending = status != 204;
        }
        if (sync_configured && network_ready && count && !platform_monotonic(&now)
            && (now.tv_sec > next_scan.tv_sec
                || (now.tv_sec == next_scan.tv_sec && now.tv_nsec >= next_scan.tv_nsec))) {
            next_scan = now;
            next_scan.tv_sec += SAVE_SCAN_INTERVAL_SECONDS;
            for (size_t i = 0; !sync_halted && i < count && !atomic_load(stopping); ++i)
                sync_halted = sync_scan_profile(config, state_path, &profiles[i], stopping, scan_report_pending) == -2;
            scan_report_pending = 0;
        }
        // Probe game initialization sooner without increasing steady-state HTTP traffic.
        if (!wait_tick(stopping, known_title && !network_ready && !sync_halted ? SAVEDATA_RETRY_SECONDS : SYNC_INTERVAL_SECONDS))
            break;
    }
    free(rosters);
}

void sync_worker_run(const char *config_path, const char *staging_root, const char *state_path,
                     PlatformConfig *config, const atomic_bool *stopping)
{
    platform_log_checkpoint("Worker deferring startup I/O for 15 seconds");
    if (wait_tick(stopping, WORKER_STARTUP_DELAY))
        monitor_saves(config_path, staging_root, state_path, config, stopping);
}
