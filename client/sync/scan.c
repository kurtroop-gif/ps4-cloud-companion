#define _POSIX_C_SOURCE 200809L

#include "scan.h"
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
    unsigned uploaded;
    int report_missing;
    unsigned native_slots;
    char current_title[10];
} Scan;

static int sync_slot(Scan *scan, const char *title, const char *slot, const char *fingerprint,
                     const char *source, uint64_t size, time_t mtime, long nanoseconds)
{
    size_t length = strlen(slot);
    if (!length || length >= 32 || !strcmp(slot, ".") || !strcmp(slot, "..")
        || strpbrk(slot, "/\\:\r\n"))
        return 0;
    time_t now = time(NULL);
    if (atomic_load(scan->stopping) || (mtime > 0 && mtime <= now && now - mtime < 15))
        return 0;

    char record[SYNC_STATE_LINE_SIZE];
    sync_state_record(record, scan->config, scan->profile, title, slot, source, size, mtime, nanoseconds);
    int match = sync_state_matches(scan->state_path, record);
    if (match < 0) {
        platform_log("Save sync: could not read sync_state.txt");
        return -1;
    }
    if (match)
        return 0;
    int status = platform_savedata_backup_title(scan->config, scan->profile, title, slot, fingerprint);
    if (status == -2)
        return -2;
    if (status) {
        return 0;
    }
    if (sync_state_write(scan->state_path, record)) {
        platform_log("Save sync: could not save sync_state.txt");
        return -1;
    }
    ++scan->uploaded;
    return 0;
}

static int valid_title(const char *title)
{
    return strlen(title) == 9 && !strncmp(title, "CUSA", 4)
        && strspn(title + 4, "0123456789") == 5;
}

typedef struct {
    Scan *scan;
    const char *title;
    const char *fingerprint;
} ImageTitle;

static int sync_image_slot(void *context, const char *slot, uint64_t size, time_t mtime, long nanoseconds)
{
    ImageTitle *image = context;
    return sync_slot(image->scan, image->title, slot, image->fingerprint, "image", size, mtime, nanoseconds);
}

static int scan_title(void *context, const char *title)
{
    Scan *scan = context;
    if (atomic_load(scan->stopping))
        return -1;
    if (!valid_title(title))
        return 0;
    int current = !strcmp(title, scan->current_title);
    if (current && scan->native_slots)
        return 0;
    char fingerprint[65];
    int fingerprint_error = current ? 0 : platform_savedata_fingerprint(title, fingerprint);
    if (fingerprint_error && !scan->report_missing)
        return 0;
    ImageTitle image = {.scan = scan, .title = title, .fingerprint = current ? NULL : fingerprint};
    return platform_savedata_visit_images(scan->profile->id, scan->root, title,
                                          fingerprint_error, scan->report_missing, scan->stopping,
                                          sync_image_slot, &image);
}

static int sync_current_slot(void *context, const char *slot, time_t mtime, uint64_t blocks)
{
    Scan *scan = context;
    ++scan->native_slots;
    return sync_slot(scan, scan->current_title, slot, NULL, "native", blocks, mtime, 0);
}

typedef struct {
    Scan *scan;
    const char *title;
    const char *fingerprint;
    unsigned slots;
} AppTitle;

static int sync_app_slot(void *context, const char *slot, time_t mtime, uint64_t blocks)
{
    AppTitle *app = context;
    ++app->slots;
    return sync_slot(app->scan, app->title, slot, app->fingerprint, "appmeta", blocks, mtime, 0);
}

static int scan_app_title(void *context, const char *title)
{
    Scan *scan = context;
    if (atomic_load(scan->stopping))
        return -1;
    if (!valid_title(title) || !strcmp(title, scan->current_title))
        return 0;
    char fingerprint[65];
    int error = platform_savedata_fingerprint(title, fingerprint);
    AppTitle app = {.scan = scan, .title = title, .fingerprint = fingerprint};
    int status = error ? 0 : platform_savedata_visit_slots((int32_t)scan->profile->id, title, sync_app_slot, &app, 0);
    if (scan->report_missing) {
        char message[144];
        snprintf(message, sizeof(message), "Save catalog user %08x %s: keystone errno 0x%x, search 0x%08x, slots %u",
                 (unsigned)scan->profile->id, title, (unsigned)error, (unsigned)status, app.slots);
        platform_log(message);
    }
    return status == -2 ? -2 : 0;
}

int sync_scan_profile(const PlatformConfig *config, const char *state_path, const ConsoleProfile *profile,
                     const atomic_bool *stopping, int report)
{
    char root[64];
    platform_savedata_root(root, profile->id);
    Scan scan = {.config = config, .root = root, .state_path = state_path, .profile = profile, .stopping = stopping,
                 .report_missing = report};
    int status = 0;
    if (!platform_savedata_current_title(scan.current_title)) {
        status = platform_savedata_visit_slots((int32_t)profile->id, NULL, sync_current_slot, &scan, 0);
        if (report || status < -2) {
            char message[112];
            if (status < -2)
                snprintf(message, sizeof(message), "SaveData search user %08x %s failed: 0x%08x",
                         (unsigned)profile->id, scan.current_title, (unsigned)status);
            else
                snprintf(message, sizeof(message), "SaveData search user %08x %s: %u slots seen",
                         (unsigned)profile->id, scan.current_title, scan.native_slots);
            platform_log(message);
        }
    }
    if (status != -2) {
        int catalog_status = platform_save_dirs(root, scan_title, &scan);
        if (report && catalog_status == -1) {
            char message[120];
            snprintf(message, sizeof(message), "Save catalog user %08x unavailable (errno 0x%x)",
                     (unsigned)profile->id, (unsigned)errno);
            platform_log(message);
        }
        if (catalog_status == -1) {
            catalog_status = platform_savedata_visit_apps(scan_app_title, &scan);
            if (report && catalog_status == -1) {
                char message[96];
                snprintf(message, sizeof(message), "Scan /user/appmeta user %08x failed: errno 0x%x",
                         (unsigned)profile->id, (unsigned)errno);
                platform_log(message);
            }
        }
        if (catalog_status == -2)
            status = -2;
    }
    if (scan.uploaded) {
        char message[96];
        snprintf(message, sizeof(message), "Cloud Companion: %u saves backed up", scan.uploaded);
        platform_log(message);
        platform_notify(message);
    }
    return status;
}
