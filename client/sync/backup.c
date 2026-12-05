#define _POSIX_C_SOURCE 200809L

#include "backup.h"
#include "../core/sav1.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    int fd;
    size_t offset;
} FileStream;

typedef struct {
    int fd;
    const char *path;
} SaveRoot;

static size_t stream_read(void *context, uint8_t *data, size_t size)
{
    FileStream *stream = context;
    if (platform_read_at(&stream->fd, stream->offset, data, size))
        return 0;
    stream->offset += size;
    return size;
}

static int read_save_entry(void *context, size_t offset, uint8_t *data, size_t size)
{
    if (!platform_read_at(context, offset, data, size))
        return 0;
    platform_log_file_error("Backup: reading mounted save file", errno);
    return -1;
}

static int write_upload_spool(void *context, size_t offset, const uint8_t *data, size_t size)
{
    if (!platform_write_at(context, offset, data, size))
        return 0;
    platform_log_file_error("Backup: writing encrypted upload spool", errno);
    return -1;
}


typedef struct {
    char *path;
    size_t prefix;
    unsigned depth;
    PackerFile visit;
    void *context;
} SaveWalk;

static int walk_entry(void *context, int fd, const char *root_path, const char *name)
{
    SaveWalk *walk = context;
    if (!strcmp(name, ".") || !strcmp(name, ".."))
        return 0;
    size_t prefix = walk->prefix;
    char *path = walk->path;
    int n = snprintf(path + prefix, PACKER_PATH_MAX + 1 - prefix, "%s", name);
    if (n < 1 || (size_t)n > PACKER_PATH_MAX - prefix || !packer_valid_path(path + prefix)
        || strchr(name, '/')) {
        platform_log("Backup: unsupported save entry name or path length");
        return -1;
    }
    int child = platform_open_save_entry(fd, root_path, path, name);
    if (child < 0) {
        platform_log_file_error("Backup: opening save entry", errno);
        return -1;
    }
    struct stat info;
    int result;
    if (platform_fstat(child, &info)) {
        platform_log_file_error("Backup: reading save entry metadata", errno);
        result = -1;
    } else if (S_ISDIR(info.st_mode) && walk->depth < 16 && prefix + (size_t)n < PACKER_PATH_MAX) {
        path[prefix + (size_t)n] = '/';
        SaveWalk nested = *walk;
        nested.depth++;
        nested.prefix += (size_t)n + 1;
        return platform_walk_entries(child, root_path, walk_entry, &nested);
    } else if (S_ISREG(info.st_mode) && info.st_size >= 0 && info.st_size <= PS4CS_MAX_SIZE) {
        result = walk->visit(walk->context, path, (size_t)info.st_size, read_save_entry, &child);
    } else {
        platform_log("Backup: save entry type, size or directory depth exceeds packer limits");
        result = -1;
    }
    platform_close_file(child, 0);
    return result;
}

static int walk_root(void *context, PackerFile visit, void *visitor)
{
    SaveRoot *root = context;
    int fd = root->fd;
    root->fd = -1; /* platform_walk_entries takes ownership. */
    char path[PACKER_PATH_MAX + 1];
    SaveWalk walk = {.path = path, .visit = visit, .context = visitor};
    return platform_walk_entries(fd, root->path, walk_entry, &walk);
}

int platform_prepare_backup(const PlatformConfig *config, const SfoMetadata *provided, BackupSpool *prepared)
{
    uint8_t key[PS4CS_KEY_SIZE], iv[PS4CS_IV_SIZE];
    uint8_t *scratch = NULL;
    SaveRoot root = {.fd = -1, .path = config->backup_dir};
    int sfo = -1, spool = -1, result_code = -1;
    if (crypto_parse_key(config->save_key, key))
        goto done;
    if (platform_random(iv, sizeof(iv)))
        goto done;
    root.fd = platform_open_save_root(root.path);
    if (root.fd < 0) {
        platform_log_file_error("Backup: opening save root", errno);
        goto done;
    }
    SfoMetadata metadata;
    if (provided) {
        metadata = *provided;
    } else {
        sfo = platform_open_save_entry(root.fd, root.path, "param.sfo", "param.sfo");
        if (sfo < 0 || platform_parse_sfo_fd(sfo, NULL, &metadata))
            goto done;
    }
    spool = platform_temp_fd();
    if (spool < 0) {
        platform_log_file_error("Backup: creating upload spool", errno);
        goto done;
    }
    // Materialize the header before streaming ciphertext. The final digest replaces it.
    const uint8_t header[PS4CS_HEADER_SIZE] = {0};
    if (write_upload_spool(&spool, 0, header, sizeof(header)))
        goto done;
    scratch = malloc(PS4CS_CHUNK_SIZE);
    if (!scratch) {
        platform_log("Backup: could not allocate encryption buffer");
        goto done;
    }
    size_t size;
    if (packer_seal(walk_root, &root, key, iv, write_upload_spool, &spool, scratch, &size)) {
        platform_log("Backup: save packing or encryption failed");
        goto done;
    }
    platform_log("Backup: encrypted container ready for upload");
    *prepared = (BackupSpool){.fd = spool, .size = size, .metadata = metadata};
    spool = -1;
    result_code = 0;
done:
    for (size_t i = 0; i < sizeof(key); ++i)
        ((volatile uint8_t *)key)[i] = 0;
    free(scratch);
    if (spool >= 0)
        platform_close_file(spool, 0);
    if (sfo >= 0)
        platform_close_file(sfo, 0);
    if (root.fd >= 0)
        platform_close_file(root.fd, 0);
    return result_code;
}

int platform_upload_backup(const PlatformConfig *config, BackupSpool *spool, UploadResult *result)
{
    FileStream stream = {.fd = spool->fd};
    return companion_upload_source(config->base_url, config->api_token, spool->metadata.title_id,
                                   spool->metadata.title, stream_read, &stream, spool->size,
                                   &spool->fd, &spool->metadata, result);
}

void platform_discard_backup(BackupSpool *spool)
{
    if (spool->fd >= 0)
        platform_close_file(spool->fd, 0);
    spool->fd = -1;
}

int platform_backup(const PlatformConfig *config, UploadResult *result)
{
    BackupSpool spool = {.fd = -1};
    int status = platform_prepare_backup(config, NULL, &spool);
    if (!status)
        status = platform_upload_backup(config, &spool, result);
    platform_discard_backup(&spool);
    return status;
}
