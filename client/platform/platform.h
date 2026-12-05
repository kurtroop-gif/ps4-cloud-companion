#ifndef COMPANION_PLATFORM_H
#define COMPANION_PLATFORM_H

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/stat.h>
#include <time.h>

#include "../core/config.h"
#include "../core/protocol.h"

typedef enum { HTTP_GET, HTTP_POST } HttpMethod;
typedef int (*HttpWrite)(void *context, const uint8_t *buffer, size_t size);
typedef size_t (*HttpRead)(void *context, uint8_t *buffer, size_t capacity);

typedef struct {
    HttpMethod method;
    const char *url;
    const char *bearer;
    const char *content_type;
    const void *body;
    size_t body_size;
    HttpRead read;
    void *read_context;
    HttpWrite response_write;
    void *response_context;
    const int *body_fd; /* Optional seekable body at offset zero. */
} HttpRequest;

typedef int (*DirectoryVisitor)(void *context, const char *name);

void platform_log(const char *message);
void platform_notify(const char *message);
void platform_log_checkpoint(const char *message);

int platform_monotonic(struct timespec *now);
void platform_sleep_ms(unsigned milliseconds);

int platform_create_config(const char *path);
int platform_config_missing(const char *path);
/* Apply a one-shot HTTPS migration, returning 0 if absent, 1 if consumed, or -1 on error. */
int platform_preserve_config(const char *path);
int platform_reset_sync_state(const char *path);
int platform_config_migrate(const char *path, PlatformConfig *config);
int platform_read_config(const char *path, PlatformConfig *config);
int platform_write_config(const char *path, const PlatformConfig *config);
void platform_set_legacy_tls(int enabled);
/* Returns 0 for a completed exchange, including HTTP error statuses. */
int platform_http(const HttpRequest *request, char *response, size_t capacity, int *status);
int platform_save_dirs(const char *root, DirectoryVisitor visit, void *context);

int platform_temp_fd(void);
int platform_open_save_root(const char *path);
int platform_close_file(int fd, int durable);
int platform_make_restore_dir(const char *root, char *path, size_t capacity);

typedef int (*TextLineVisitor)(void *context, const char *line);
typedef int (*TextFileWriter)(void *context, FILE *output);
/* Text visitors return 0 to continue, 1 to stop, or -1 on error. */
int platform_visit_text_lines(const char *path, char *line, size_t capacity,
                              TextLineVisitor visit, void *context);
/* Writers return 0 to publish, 1 to discard, or -1 on error. */
int platform_publish_text(const char *path, const char *temp_suffix, int durable,
                          TextFileWriter write, void *context);
int platform_random(uint8_t *data, size_t size);

/* Descriptors and metadata are normalized by the backend before use. */
int platform_fstat(int fd, struct stat *info);
int platform_lstat(const char *path, struct stat *info);
int platform_read_at(void *context, size_t offset, uint8_t *data, size_t size);
int platform_write_at(void *context, size_t offset, const uint8_t *data, size_t size);
int platform_open_save_entry(int parent, const char *root, const char *relative, const char *name);
typedef int (*FileEntryVisitor)(void *context, int parent, const char *root, const char *name);
/* Takes ownership of fd, including when the callback stops traversal. */
int platform_walk_entries(int fd, const char *root, FileEntryVisitor visit, void *context);
int platform_parse_sfo_fd(int fd, const char *title_id, SfoMetadata *metadata);
int platform_read_save_sfo(const char *path, const char *title_id, SfoMetadata *metadata);
int platform_read_sfo(const char *path, SfoMetadata *metadata);
void platform_log_file_error(const char *operation, int error);

typedef struct {
    const char *path; /* PS4 opens checked paths from the staging root. */
    int fd;          /* Linux anchors relative opens to this directory. */
} PlatformStaging;
int platform_staging_open(PlatformStaging *stage, const char *path);
int platform_staging_file(const PlatformStaging *stage, char *path);
void platform_staging_close(PlatformStaging *stage);

/* SaveData operations. Native SDK handles and structs stay in the backend. */
enum { SAVEDATA_STARTUP_GRACE = 15 };
typedef int (*SaveSlotVisitor)(void *context, const char *slot, time_t mtime, uint64_t blocks);
typedef int (*SaveImageVisitor)(void *context, const char *slot, uint64_t size, time_t mtime, long nanoseconds);
typedef struct {
    int32_t user;
    const RestoreJob *job;
} PlatformQueuedRestore;

int platform_savedata_current_title(char title_id[10]);
size_t platform_savedata_profiles(ConsoleProfile profiles[CONSOLE_PROFILE_LIMIT]);
int platform_savedata_probe_account(const char *title_id, int32_t *foreground);
uint64_t platform_profile_account(int32_t user);
int platform_savedata_ready_for(int32_t user, unsigned seconds);
int platform_savedata_restore_ready(int32_t user);
int platform_savedata_visit_slots(int32_t user, const char *title, SaveSlotVisitor visit, void *context, int report);
void platform_savedata_root(char root[64], uint32_t user);
int platform_savedata_visit_apps(DirectoryVisitor visit, void *context);
int platform_savedata_fingerprint(const char *title, char fingerprint[65]);
int platform_savedata_visit_images(uint32_t user, const char *root, const char *title,
                                   int fingerprint_error, int report, const atomic_bool *stopping,
                                   SaveImageVisitor visit, void *context);
int platform_savedata_backup(const PlatformConfig *config, UploadResult *result);
int platform_savedata_backup_title(const PlatformConfig *config, const ConsoleProfile *profile,
                                  const char *title, const char *slot, const char *fingerprint);
int platform_apply_cloud_save(void *context, const char *directory, const char *title);
int platform_apply_queued_save(void *context, const char *directory, const char *title);
void platform_port_configured_dump(const PlatformConfig *config);

#endif
