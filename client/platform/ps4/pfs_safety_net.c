#define _POSIX_C_SOURCE 200809L

#include "../../sync/safety_net.h"
#include "../../sync/safety_net_rules.h"
#include "../platform.h"
#include "files.h"
#include "platform_ps4.h"
#include "savedata_ps4_internal.h"
#include "../../core/sav1.h"

#include <orbis/libkernel.h>

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define DIR_FLAGS (O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
#define SAFE_PATH 1024

typedef struct {
    char source[SAFE_PATH];
    char target[SAFE_PATH];
} PathPair;

static int path_join(char *out, const char *parent, const char *name)
{
    int size = snprintf(out, SAFE_PATH, "%s/%s", parent, name);
    return size < 0 || size >= SAFE_PATH ? -1 : 0;
}

static int log_error(const char *operation, const char *path, int code)
{
    char log[224];
    snprintf(log, sizeof(log), "Restore: %s %.145s: 0x%08x", operation, path, (unsigned)code);
    platform_log_checkpoint(log);
    return -1;
}

static int verify_path(const char *path, struct stat *info)
{
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0)
        return fd;
    int result = platform_fstat(fd, info);
    int error = errno;
    sceKernelClose(fd);
    return result ? (int)(UINT32_C(0x80020000) | (unsigned)error) : 0;
}

static int flush_dir(const char *path)
{
    int fd = sceKernelOpen(path, DIR_FLAGS, 0);
    if (fd < 0)
        return log_error("open directory for fsync", path, fd);
    int status = sceKernelFsync(fd);
    int closed = sceKernelClose(fd);
    if (closed < 0)
        return log_error("close directory", path, closed);
    if (status < 0)
        return log_error("fsync directory", path, status);
    return 0;
}


static int clear_tree(const char *path, unsigned depth, int keep_system);
static int remove_path(const char *path, unsigned depth)
{
    struct stat info;
    int result = verify_path(path, &info);
    if (result < 0) {
        if ((uint32_t)result == (UINT32_C(0x80020000) | ENOENT))
            return 0;
        if ((uint32_t)result != (UINT32_C(0x80020000) | ELOOP))
            return log_error("inspect path for removal", path, result);
        result = sceKernelUnlink(path);
    } else if (S_ISDIR(info.st_mode)) {
        if (clear_tree(path, depth, 0))
            return -1;
        result = sceKernelRmdir(path);
    } else {
        result = sceKernelUnlink(path);
    }
    return result < 0 ? log_error("remove", path, result) : 0;
}

static int clear_tree(const char *path, unsigned depth, int keep_system)
{
    if (depth > SAFETY_NET_TREE_DEPTH)
        return -1;
    Ps4DirectoryBatch *batch = calloc(1, sizeof(*batch));
    char *child = malloc(SAFE_PATH);
    int fd = sceKernelOpen(path, DIR_FLAGS, 0), status = -1;
    if (fd < 0)
        log_error("open directory for cleanup", path, fd);
    if (batch && child && fd >= 0) {
        const char *name;
        while ((status = ps4_next_dir_name(fd, batch, &name)) > 0) {
            if (!safety_net_skip_entry(name, keep_system)
                && (strchr(name, '/') || path_join(child, path, name) || remove_path(child, depth + 1))) {
                status = -1;
                break;
            }
        }
    }
    if (fd >= 0)
        sceKernelClose(fd);
    free(child);
    free(batch);
    return status;
}

static int create_payload_file(const char *path, int mounted_target)
{
    if (!mounted_target)
        return sceKernelOpen(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);

    // The exclusive write mount was cleared and its child directories are ours.
    // Verify the leaf is absent before using PFS's ordinary write/create flags.
    struct stat existing;
    int probe = verify_path(path, &existing);
    if ((uint32_t)probe != (UINT32_C(0x80020000) | ENOENT))
        return probe < 0 ? probe : (int)(UINT32_C(0x80020000) | EEXIST);
    return sceKernelOpen(path, O_WRONLY | O_CREAT | O_TRUNC, 0666);
}

static int copy_file(const char *source, const char *target, const char *name, off_t size,
                     uint8_t *buffer, int mounted_target)
{
    if (size < 0 || (uint64_t)size > PS4CS_MAX_SIZE)
        return -1;
    char log[192];
    snprintf(log, sizeof(log), "Restore: copying file %.128s (%llu bytes)", name, (unsigned long long)size);
    platform_log_checkpoint(log);
    int input = sceKernelOpen(source, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (input < 0)
        return log_error("open source file", source, input);
    struct stat info;
    int output = -1, status = -1;
    if (platform_fstat(input, &info) || !S_ISREG(info.st_mode) || info.st_size != size)
        goto done;
    output = create_payload_file(target, mounted_target);
    if (output < 0) {
        log_error(mounted_target ? "create mounted payload file (WRONLY|CREAT|TRUNC)"
                                 : "create staged destination file", target, output);
        goto done;
    }
    for (size_t offset = 0; offset < (size_t)size;) {
        size_t count = (size_t)size - offset;
        if (count > PS4CS_CHUNK_SIZE)
            count = PS4CS_CHUNK_SIZE;
        if (platform_read_at(&input, offset, buffer, count)
            || platform_write_at(&output, offset, buffer, count)) {
            log_error("copy file errno", target, errno);
            goto done;
        }
        offset += count;
    }
    int flushed = sceKernelFsync(output);
    status = flushed < 0 ? log_error("fsync file", target, flushed) : 0;
done:
    if (output >= 0 && sceKernelClose(output) < 0)
        status = -1;
    sceKernelClose(input);
    if (status)
        platform_log_checkpoint("Restore: file copy or fsync failed");
    return status;
}

enum TreeMode { STAGE_TREE, WRITE_MOUNT, VERIFY_MOUNT };

static int verify_file(const char *path, off_t size, uint8_t *buffer)
{
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0)
        return log_error("open restored file", path, fd);
    struct stat info;
    int result = -1;
    if (!platform_fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size == size
        && size >= 0 && (uint64_t)size <= PS4CS_MAX_SIZE) {
        result = 0;
        for (size_t offset = 0; offset < (size_t)size;) {
            size_t count = (size_t)size - offset;
            if (count > PS4CS_CHUNK_SIZE)
                count = PS4CS_CHUNK_SIZE;
            if (platform_read_at(&fd, offset, buffer, count)) {
                result = -1;
                break;
            }
            offset += count;
        }
    }
    if (sceKernelClose(fd) < 0)
        result = -1;
    return result ? log_error("verify restored file size or readability", path, result) : 0;
}

static int verified_dir(const char *path);

static int copy_tree(const char *source, const char *target, unsigned depth, int keep_system,
                     uint8_t *buffer, size_t *files, enum TreeMode mode)
{
    if (depth > SAFETY_NET_TREE_DEPTH)
        return -1;
    Ps4DirectoryBatch *batch = calloc(1, sizeof(*batch));
    PathPair *child = malloc(sizeof(*child));
    int fd = sceKernelOpen(source, DIR_FLAGS, 0), status = -1;
    if (fd < 0)
        log_error("open copy source directory", source, fd);
    if (batch && child && fd >= 0) {
        const char *name;
        while ((status = ps4_next_dir_name(fd, batch, &name)) > 0) {
            if (safety_net_skip_entry(name, keep_system))
                continue;
            struct stat info;
            status = -1;
            if (!packer_valid_path(name) || strchr(name, '/')
                || path_join(child->source, source, name) || path_join(child->target, target, name)) {
                log_error("invalid copy entry", name, EINVAL);
                break;
            }
            int inspected = verify_path(child->source, &info);
            if (inspected < 0) {
                log_error("inspect copy entry", child->source, inspected);
                break;
            }
            if (S_ISDIR(info.st_mode)) {
                int created = mode == VERIFY_MOUNT ? verified_dir(child->target)
                                                   : sceKernelMkdir(child->target, 0700);
                if (created < 0) {
                    log_error("create copy directory", child->target, created);
                    break;
                }
                if (copy_tree(child->source, child->target, depth + 1, 0, buffer, files, mode))
                    break;
            } else if (S_ISREG(info.st_mode)) {
                int result = mode == VERIFY_MOUNT ? verify_file(child->target, info.st_size, buffer)
                    : copy_file(child->source, child->target, name, info.st_size, buffer, mode == WRITE_MOUNT);
                if (result)
                    break;
                ++*files;
            } else {
                break;
            }
        }
    }
    if (fd >= 0)
        sceKernelClose(fd);
    free(child);
    free(batch);
    return status ? -1 : mode == VERIFY_MOUNT ? 0 : flush_dir(target);
}

static int stage_tree(const char *source, char *target, uint8_t *buffer, size_t *files, int *created)
{
    if (!mkdtemp(target))
        return log_error("create private staging directory errno", target, errno);
    *created = 1;
    return copy_tree(source, target, 0, 1, buffer, files, STAGE_TREE);
}

static int publish_snapshot(const char *directory, const char *staged,
                            const char *latest, const char *previous)
{
    struct stat info;
    int status = verify_path(latest, &info);
    int exists = !status;
    if (!exists && (uint32_t)status != (UINT32_C(0x80020000) | ENOENT))
        return log_error("inspect latest snapshot", latest, status);
    if (exists) {
        if (!S_ISDIR(info.st_mode) || remove_path(previous, 0))
            return -1;
        status = sceKernelRename(latest, previous);
        if (status < 0)
            return log_error("rotate latest snapshot", latest, status);
    }
    status = sceKernelRename(staged, latest);
    if (status < 0) {
        if (exists)
            sceKernelRename(previous, latest);
        return log_error("publish Safety Net snapshot", latest, status);
    }
    return flush_dir(directory);
}

typedef struct {
    char root[SAFE_PATH];
    char snapshot[SAFE_PATH];
    char latest[SAFE_PATH];
    char previous[SAFE_PATH];
} RestorePaths;

typedef struct {
    const RestorePaths *paths;
    const char *mounted;
    const char *incoming;
    uint8_t *buffer;
} PayloadReplacement;

static int replace_payload(void *context, int rollback)
{
    PayloadReplacement *target = context;
    platform_log_checkpoint(rollback ? "Restore: rolling back from Safety Net"
                            : "Restore: replacing mounted game files; preserving sce_sys");
    const char *source = rollback ? target->paths->latest : target->incoming;
    size_t copied = 0;
    if (clear_tree(target->mounted, 0, 1)
        || copy_tree(source, target->mounted, 0, 1, target->buffer, &copied, WRITE_MOUNT))
        return -1;
    return rollback || copied ? 0 : -1;
}

static int verified_dir(const char *path)
{
    int fd = sceKernelOpen(path, DIR_FLAGS, 0);
    return fd < 0 ? log_error("verify directory", path, fd) : sceKernelClose(fd);
}

static int snapshot_root(char *root, const char *base, uint32_t user, const char *title, const char *slot)
{
    if (!safety_net_valid_title(title) || !*slot || strlen(slot) > 31
        || !strcmp(slot, ".") || !strcmp(slot, "..") || strpbrk(slot, "/\\:\r\n")
        || verified_dir(base))
        return -1;
    int n = snprintf(root, SAFE_PATH, "%s/%08x", base, (unsigned)user);
    if (n < 0 || n >= SAFE_PATH)
        return -1;
    const char *levels[] = {title, slot};
    for (size_t i = 0; i <= sizeof(levels) / sizeof(*levels); ++i) {
        if ((mkdir(root, 0700) && errno != EEXIST) || verified_dir(root))
            return -1;
        if (i == sizeof(levels) / sizeof(*levels))
            break;
        int added = snprintf(root + n, SAFE_PATH - (size_t)n, "/%s", levels[i]);
        if (added < 0 || added >= SAFE_PATH - n)
            return -1;
        n += added;
    }
    return 0;
}

int ps4_safety_net_restore(const char *mounted, const char *incoming, const char *backup_root,
                           uint32_t user, const char *title_id, const char *slot)
{
    RestorePaths *paths = calloc(1, sizeof(*paths));
    uint8_t *buffer = malloc(PS4CS_CHUNK_SIZE);
    int status = -1, snapshot = 0;
    if (!paths || !buffer || verified_dir(mounted) || verified_dir(incoming)
        || snapshot_root(paths->root, backup_root, user, title_id, slot)
        || path_join(paths->snapshot, paths->root, ".snapshot.XXXXXX")
        || path_join(paths->latest, paths->root, "latest")
        || path_join(paths->previous, paths->root, "previous"))
        goto done;
    size_t files = 0;
    // SAV1 was already unpacked to a private staging directory before mounting.
    platform_log_checkpoint("Restore: taking Safety Net snapshot");
    if (stage_tree(mounted, paths->snapshot, buffer, &files, &snapshot)
        || publish_snapshot(paths->root, paths->snapshot, paths->latest, paths->previous))
        goto done;
    PayloadReplacement replacement = {.paths = paths, .mounted = mounted, .incoming = incoming,
                                      .buffer = buffer};
    status = safety_net_replace(replace_payload, &replacement);
done:
    if (snapshot)
        remove_path(paths->snapshot, 0);
    free(buffer);
    free(paths);
    return status;
}

int safety_net_remove_staging(const char *path)
{
    return remove_path(path, 0);
}


int ps4_verify_restored_payload(const char *incoming, const char *mounted)
{
    uint8_t *buffer = malloc(PS4CS_CHUNK_SIZE);
    size_t files = 0;
    if (!buffer)
        return -1;
    int status = copy_tree(incoming, mounted, 0, 1, buffer, &files, VERIFY_MOUNT);
    free(buffer);
    return status || !files ? -1 : 0;
}
