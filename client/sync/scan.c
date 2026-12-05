#define _POSIX_C_SOURCE 200809L

#include "scan.h"
#include "save_schedule.h"
#include "sync_state.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    const PlatformConfig *config;
    const char *root;
    const char *state_path;
    const atomic_bool *stopping;
    const ConsoleProfile *profile;
    struct timespec *last_mount;
    unsigned uploaded;
    int report_missing;
    char current_title[10];
} Scan;

typedef struct {
    Scan *scan;
    const char *title;
    const char *fingerprint;
} ImageTitle;

typedef struct {
    ImageTitle *image;
    const char *slot;
    const SaveSlotStamp *expected;
} BackupCandidate;

static int same_file_stamp(const SaveFileStamp *first, const SaveFileStamp *second)
{
    return first->size == second->size && first->modified.tv_sec == second->modified.tv_sec
        && first->modified.tv_nsec == second->modified.tv_nsec;
}

static int attempt_backup(void *context)
{
    BackupCandidate *candidate = context;
    ImageTitle *image = candidate->image;
    Scan *scan = image->scan;
    struct timespec now;
    do {
        if (atomic_load(scan->stopping))
            return 1;
        if (platform_monotonic(&now))
            return -1;
        if (sync_elapsed(scan->last_mount, &now, BACKUP_MOUNT_INTERVAL_SECONDS))
            break;
        platform_sleep_ms(100);
    } while (1);
    SaveSlotStamp latest;
    if (platform_savedata_stat_slot(scan->root, image->title, candidate->slot, &latest)
        || !same_file_stamp(&latest.image, &candidate->expected->image)
        || !same_file_stamp(&latest.key, &candidate->expected->key))
        return 1;
    int status = platform_savedata_backup_title(scan->config, scan->profile, image->title,
                                                candidate->slot, image->fingerprint);
    // Start the interval after unmount (and any upload), including busy and failed attempts.
    if (platform_monotonic(scan->last_mount))
        return status == -2 ? -2 : -1;
    return status == -2 ? -2 : status ? 1 : 0;
}

static int recently_modified(time_t now, const SaveFileStamp *stamp)
{
    return stamp->modified.tv_sec > 0 && difftime(now, stamp->modified.tv_sec) < 15;
}

static int sync_image_slot(void *context, const char *slot, const SaveSlotStamp *stamp)
{
    ImageTitle *image = context;
    Scan *scan = image->scan;
    time_t now = time(NULL);
    if (now == (time_t)-1 || recently_modified(now, &stamp->image) || recently_modified(now, &stamp->key))
        return 0;
    char record[SYNC_STATE_LINE_SIZE];
    sync_state_record(record, scan->config, scan->profile, image->title, slot, stamp);
    BackupCandidate candidate = {.image = image, .slot = slot, .expected = stamp};
    int result = sync_backup_if_changed(scan->state_path, record, attempt_backup, &candidate);
    if (result < 0)
        return result;
    scan->uploaded += (unsigned)result;
    return 0;
}

static int scan_title(void *context, const char *title)
{
    Scan *scan = context;
    if (atomic_load(scan->stopping))
        return -1;
    if (strlen(title) != 9 || strncmp(title, "CUSA", 4) || strspn(title + 4, "0123456789") != 5)
        return 0;
    int current = !strcmp(title, scan->current_title);
    char fingerprint[65];
    int fingerprint_error = current ? 0 : platform_savedata_fingerprint(title, fingerprint);
    if (fingerprint_error && !scan->report_missing)
        return 0;
    ImageTitle image = {.scan = scan, .title = title, .fingerprint = current ? NULL : fingerprint};
    return platform_savedata_visit_images(scan->profile->id, scan->root, title, fingerprint_error,
                                          scan->report_missing, scan->stopping, sync_image_slot, &image);
}

static int scan_other_title(void *context, const char *title)
{
    Scan *scan = context;
    return !strcmp(title, scan->current_title) ? 0 : scan_title(scan, title);
}

int sync_scan_profile(const PlatformConfig *config, const char *state_path, const ConsoleProfile *profile,
                      const atomic_bool *stopping, int report, struct timespec *last_mount)
{
    char root[64];
    platform_savedata_root(root, profile->id);
    Scan scan = {.config = config, .root = root, .state_path = state_path, .profile = profile,
                 .stopping = stopping, .report_missing = report, .last_mount = last_mount};
    int status = 0;
    if (!platform_savedata_current_title(scan.current_title))
        status = scan_title(&scan, scan.current_title);
    if (!status)
        status = platform_save_dirs(root, scan_other_title, &scan);
    if (status == -1 && report && !atomic_load(stopping)) {
        char message[128];
        snprintf(message, sizeof(message), "Save catalog user %08x unavailable (errno 0x%x); no mount fallback",
                 (unsigned)profile->id, (unsigned)errno);
        platform_log(message);
    }
    if (scan.uploaded) {
        char message[96];
        snprintf(message, sizeof(message), "Cloud Companion: %u saves backed up", scan.uploaded);
        platform_log(message);
    }
    return status;
}
