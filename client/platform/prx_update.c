#define _POSIX_C_SOURCE 200809L

#include "prx_update.h"
#include "../core/vendor/sha256/sha256.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    char incoming[PLATFORM_PATH_SIZE + 4];
    char backup[PLATFORM_PATH_SIZE + 4];
} UpdatePaths;

typedef struct {
    int fd;
    size_t size;
} Download;

static int update_paths(const char *path, UpdatePaths *names)
{
    if (strlen(path) >= PLATFORM_PATH_SIZE)
        return -1;
    snprintf(names->incoming, sizeof(names->incoming), "%s.new", path);
    snprintf(names->backup, sizeof(names->backup), "%s.bak", path);
    return 0;
}

static int remove_file(const char *path)
{
    return unlink(path) && errno != ENOENT ? -1 : 0;
}

int platform_prx_digest(const char *path, char digest[PRX_SHA256_SIZE])
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    struct stat info;
    uint8_t buffer[4096] = {0};
    size_t elf, size;
    int status = -1;
    if (platform_fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_size < 4 || info.st_size > PRX_MAX_SIZE)
        goto done;
    size = (size_t)info.st_size;
    if (platform_read_at(&fd, 0, buffer, size < 32 ? size : 32)
        || prx_elf_offset(buffer, size, &elf)
        || platform_read_at(&fd, elf, buffer, 4) || memcmp(buffer, "\x7f" "ELF", 4))
        goto done;

    SHA256_CTX hash;
    uint8_t bytes[SHA256_BLOCK_SIZE];
    sha256_init(&hash);
    for (size_t offset = 0; offset < size;) {
        size_t count = size - offset < sizeof(buffer) ? size - offset : sizeof(buffer);
        if (platform_read_at(&fd, offset, buffer, count))
            goto done;
        sha256_update(&hash, buffer, count);
        offset += count;
    }
    sha256_final(&hash, bytes);
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof(bytes); ++i) {
        digest[2 * i] = hex[bytes[i] >> 4];
        digest[2 * i + 1] = hex[bytes[i] & 15];
    }
    digest[PRX_SHA256_SIZE - 1] = '\0';
    status = 0;
done:
    close(fd);
    return status;
}

int platform_prx_cleanup(const char *path)
{
    UpdatePaths names;
    if (update_paths(path, &names))
        return -1;
    int status = remove_file(names.incoming);
    char digest[PRX_SHA256_SIZE];
    if (platform_prx_digest(path, digest) && !platform_prx_digest(names.backup, digest)) {
        if (rename(names.backup, path))
            return -1;
        return status;
    }
    return remove_file(names.backup) || status ? -1 : 0;
}

static int download_chunk(void *context, const uint8_t *data, size_t size)
{
    Download *incoming = context;
    if (size > PRX_MAX_SIZE - incoming->size
        || platform_write_at(&incoming->fd, incoming->size, data, size))
        return -1;
    incoming->size += size;
    return 0;
}

int platform_prx_update(const char *path, const char *digest, PrxDownload download, void *source)
{
    UpdatePaths names;
    char actual[PRX_SHA256_SIZE];
    if (!prx_digest_valid(digest) || update_paths(path, &names)
        || platform_prx_digest(path, actual))
        return -1;
    if (!strcmp(actual, digest))
        return 0;

    Download incoming = {.fd = open(names.incoming, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0644)};
    if (incoming.fd < 0)
        return -1;
    int failed = download(source, download_chunk, &incoming) || fsync(incoming.fd);
    if (close(incoming.fd))
        failed = 1;

    int result = -1;
    if (failed || platform_prx_digest(names.incoming, actual) || strcmp(actual, digest)
        || link(path, names.backup))
        goto done;
    if (rename(names.incoming, path))
        goto remove_backup;
    if (platform_prx_digest(path, actual) || strcmp(actual, digest)) {
        /* Keep the original available for startup recovery if the filesystem refuses rollback. */
        if (rename(names.backup, path))
            goto done;
    } else {
        result = 1;
    }
remove_backup:
    if (remove_file(names.backup))
        result = -1;
done:
    if (remove_file(names.incoming))
        result = -1;
    return result;
}
