#define _POSIX_C_SOURCE 200809L

#include "restore.h"
#include "safety_net.h"
#include "../core/sav1.h"
#include "../net/companion.h"

#include <stdio.h>
#include <stdlib.h>

typedef struct {
    int fd;
    size_t size;
} Download;

static int download_chunk(void *context, const uint8_t *data, size_t size)
{
    Download *download = context;
    if (size > PS4CS_MAX_SIZE - download->size
        || platform_write_at(&download->fd, download->size, data, size))
        return -1;
    download->size += size;
    return 0;
}

static int unpack_file(int source, size_t *offset, size_t length, int file, uint8_t *scratch)
{
    for (size_t written = 0; written < length;) {
        size_t chunk = length - written;
        if (chunk > PS4CS_CHUNK_SIZE)
            chunk = PS4CS_CHUNK_SIZE;
        if (platform_read_at(&source, *offset, scratch, chunk)
            || platform_write_at(&file, written, scratch, chunk))
            return -1;
        *offset += chunk;
        written += chunk;
    }
    return 0;
}

typedef struct {
    int source;
    PlatformStaging *staging;
    uint8_t *scratch;
} Unpack;

static int stage_record(void *context, char *path, size_t offset, size_t length)
{
    Unpack *output = context;
    char message[192];
    snprintf(message, sizeof(message), "Restore: staging file %.128s (%zu bytes)", path, length);
    platform_log_checkpoint(message);
    int file = platform_staging_file(output->staging, path);
    if (file < 0)
        return -1;
    int result = unpack_file(output->source, &offset, length, file, output->scratch);
    return platform_close_file(file, !result) || result ? -1 : 0;
}

static int restore_download(const PlatformConfig *config, uint64_t id, int queued, int encrypted,
                                const char *title_id, const char *staging_root,
                                RestoreApply apply, void *context)
{
    uint8_t key[PS4CS_KEY_SIZE] = {0};
    if (encrypted && crypto_parse_key(config->save_key, key))
        return -1;
    int result = -1, decrypted = -1;
    char stage[PLATFORM_PATH_SIZE + 24];
    uint8_t *scratch = NULL;
    Download download = {.fd = platform_temp_fd()};
    if (download.fd < 0)
        goto done;
    platform_log_checkpoint("Restore: starting package download");
    int status = queued ? companion_restore_package(config->base_url, config->api_token, id,
                                                    download_chunk, &download)
                        : companion_download_save(config->base_url, config->api_token, id,
                                                  title_id, download_chunk, &download);
    if (status) {
        platform_log_checkpoint("Restore: package download failed");
        goto done;
    }
    platform_log_checkpoint("Restore: package download complete");
    scratch = malloc(PS4CS_CHUNK_SIZE);
    if (!scratch)
        goto done;
    if (encrypted) {
        platform_log_checkpoint("Restore: verifying and decrypting PS4CS");
        decrypted = platform_temp_fd();
        if (decrypted < 0 || crypto_open(key, download.size, platform_read_at, &download.fd,
                                         platform_write_at, &decrypted, scratch))
            goto done;
        platform_close_file(download.fd, 0);
        download.size -= PS4CS_HEADER_SIZE;
    } else {
        decrypted = download.fd;
    }
    download.fd = -1;
    if (platform_make_restore_dir(staging_root, stage, sizeof(stage)))
        goto done;
    platform_log_checkpoint("Restore: unpacking SAV1 to private staging");
    PlatformStaging staging;
    int opened = !platform_staging_open(&staging, stage);
    int unpacked = -1;
    if (opened) {
        Unpack output = {.source = decrypted, .staging = &staging, .scratch = scratch};
        unpacked = sav1_unpack(platform_read_at, &decrypted, download.size, stage_record, &output);
    }
    if (!unpacked) {
        platform_log_checkpoint("Restore: SAV1 unpacked; validating target slot");
        platform_close_file(decrypted, 0);
        decrypted = -1;
        result = apply(context, stage, title_id);
    } else {
        platform_log_checkpoint("Restore: SAV1 unpacking failed");
    }
    if (opened)
        platform_staging_close(&staging);
    if (safety_net_remove_staging(stage))
        platform_log("Could not remove private restore staging directory.");
done:
    for (size_t i = 0; i < sizeof(key); ++i)
        ((volatile uint8_t *)key)[i] = 0;
    free(scratch);
    if (decrypted >= 0)
        platform_close_file(decrypted, 0);
    if (download.fd >= 0)
        platform_close_file(download.fd, 0);
    return result;
}

int platform_restore_from_cloud(const PlatformConfig *config, uint64_t save_id,
                                const char *title, const char *root, RestoreApply apply, void *context)
{
    return restore_download(config, save_id, 0, 1, title, root, apply, context);
}

int platform_restore_job(const PlatformConfig *config, const RestoreJob *job,
                         const char *title, const char *root, RestoreApply apply, void *context)
{
    if (!platform_restore_startup_ready())
        return RESTORE_RETRY;
    return restore_download(config, job->id, 1, job->save_id != 0, title, root, apply, context);
}
