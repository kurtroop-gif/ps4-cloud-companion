#define _XOPEN_SOURCE 700

#include "../../sync/safety_net.h"
#include "../../sync/safety_net_rules.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../../core/crypto.h"

#define DIR_FLAGS (O_RDONLY | O_DIRECTORY | O_NOFOLLOW)

static pthread_mutex_t restore_lock = PTHREAD_MUTEX_INITIALIZER;

static int directory_entries(int fd, DIR **out)
{
    int iterator = openat(fd, ".", DIR_FLAGS);
    if (iterator < 0)
        return -1;
    *out = fdopendir(iterator);
    if (!*out) {
        close(iterator);
        return -1;
    }
    return 0;
}


static int remove_entry(int parent, const char *name, unsigned depth);

static int clear_tree(int fd, unsigned depth, int keep_system)
{
    DIR *dir;
    if (depth > SAFETY_NET_TREE_DEPTH || directory_entries(fd, &dir))
        return -1;
    int result = 0;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            result = errno ? -1 : 0;
            break;
        }
        if (!safety_net_skip_entry(entry->d_name, keep_system) && remove_entry(fd, entry->d_name, depth)) {
            result = -1;
            break;
        }
    }
    return closedir(dir) ? -1 : result;
}

static int remove_entry(int parent, const char *name, unsigned depth)
{
    struct stat info;
    if (fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW))
        return errno == ENOENT ? 0 : -1;
    if (!S_ISDIR(info.st_mode))
        return unlinkat(parent, name, 0);
    int child = openat(parent, name, DIR_FLAGS);
    if (child < 0)
        return -1;
    int result = clear_tree(child, depth + 1, 0);
    close(child);
    return result ? -1 : unlinkat(parent, name, AT_REMOVEDIR);
}

static int copy_file(int source, int parent, const char *name, uint8_t *buffer)
{
    int fd = openat(parent, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (fd < 0)
        return -1;
    int result = -1;
    for (;;) {
        ssize_t size = read(source, buffer, PS4CS_CHUNK_SIZE);
        if (size < 0 && errno == EINTR)
            continue;
        if (size <= 0) {
            if (!size)
                result = fsync(fd);
            break;
        }
        for (ssize_t written = 0; written < size;) {
            ssize_t n = write(fd, buffer + written, (size_t)(size - written));
            if (n < 0 && errno == EINTR)
                continue;
            if (n <= 0)
                goto done;
            written += n;
        }
    }
done:
    return close(fd) ? -1 : result;
}

static int copy_tree(int source, int dest, uint8_t *buffer, unsigned depth,
                      int keep_system, size_t *files);

static int copy_entry(int source, int dest, const char *name, uint8_t *buffer,
                       unsigned depth, size_t *files)
{
    int child = openat(source, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (child < 0)
        return -1;
    struct stat info;
    int result = -1;
    if (!fstat(child, &info)) {
        if (S_ISREG(info.st_mode)) {
            result = copy_file(child, dest, name, buffer);
            if (!result)
                ++*files;
        } else if (S_ISDIR(info.st_mode) && !mkdirat(dest, name, 0700)) {
            int target = openat(dest, name, DIR_FLAGS);
            if (target >= 0) {
                result = copy_tree(child, target, buffer, depth + 1, 0, files);
                close(target);
            }
        }
    }
    close(child);
    return result;
}

static int copy_tree(int source, int dest, uint8_t *buffer, unsigned depth,
                      int keep_system, size_t *files)
{
    DIR *dir;
    if (depth > SAFETY_NET_TREE_DEPTH || directory_entries(source, &dir))
        return -1;
    int result = 0;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            result = errno ? -1 : 0;
            break;
        }
        if (!safety_net_skip_entry(entry->d_name, keep_system)
            && copy_entry(source, dest, entry->d_name, buffer, depth, files)) {
            result = -1;
            break;
        }
    }
    if (closedir(dir) || result)
        return -1;
    return fsync(dest);
}

static int stage_tree(int source, int root, const char *name, int keep_system,
                       uint8_t *buffer, size_t *files)
{
    if (remove_entry(root, name, 0) || mkdirat(root, name, 0700))
        return -1;
    int target = openat(root, name, DIR_FLAGS);
    if (target < 0)
        return -1;
    int result = copy_tree(source, target, buffer, 0, keep_system, files);
    close(target);
    return result;
}

static int publish_snapshot(int root)
{
    struct stat info;
    int latest = fstatat(root, "latest", &info, AT_SYMLINK_NOFOLLOW);
    if (latest && errno != ENOENT)
        return -1;
    if (!latest && (!S_ISDIR(info.st_mode) || remove_entry(root, "previous", 0)
                    || renameat(root, "latest", root, "previous")))
        return -1;
    if (renameat(root, ".snapshot", root, "latest")) {
        if (!latest)
            renameat(root, "previous", root, "latest");
        return -1;
    }
    return fsync(root);
}

static int replace_payload(int source, int dest, uint8_t *buffer)
{
    size_t files = 0;
    if (clear_tree(dest, 0, 1))
        return -1;
    return copy_tree(source, dest, buffer, 0, 1, &files);
}

typedef struct {
    int staged;
    int snapshot;
    int live;
    uint8_t *buffer;
} PayloadReplacement;

static int apply_payload(void *context, int rollback)
{
    const PayloadReplacement *target = context;
    return replace_payload(rollback ? target->snapshot : target->staged, target->live, target->buffer);
}

static int contains(const char *root, const char *path)
{
    size_t n = strlen(root);
    return !strncmp(root, path, n) && (n == 1 || path[n] == '\0' || path[n] == '/');
}

static int restore(const char *mounted, const char *incoming, const char *backup_root,
                    const char *title_id)
{
    char live_path[PATH_MAX], source_path[PATH_MAX], backup_path[PATH_MAX];
    if (!realpath(mounted, live_path) || !realpath(incoming, source_path)
        || !realpath(backup_root, backup_path) || contains(live_path, source_path)
        || contains(source_path, live_path) || contains(live_path, backup_path)
        || contains(backup_path, live_path) || contains(source_path, backup_path)
        || contains(backup_path, source_path))
        return -1;

    int live = -1, source = -1, backup = -1, root = -1, staged = -1, snapshot = -1;
    int result = -1;
    uint8_t *buffer = malloc(PS4CS_CHUNK_SIZE);
    if (!buffer)
        return -1;
    live = open(mounted, DIR_FLAGS);
    source = open(incoming, DIR_FLAGS);
    backup = open(backup_root, DIR_FLAGS);
    if (live < 0 || source < 0 || backup < 0
        || (mkdirat(backup, title_id, 0700) && errno != EEXIST) || fsync(backup))
        goto done;
    root = openat(backup, title_id, DIR_FLAGS);
    if (root < 0)
        goto done;
    size_t files = 0;
    if (stage_tree(source, root, ".incoming", 1, buffer, &files) || !files
        || stage_tree(live, root, ".snapshot", 0, buffer, &files) || publish_snapshot(root))
        goto done;

    staged = openat(root, ".incoming", DIR_FLAGS);
    snapshot = openat(root, "latest", DIR_FLAGS);
    if (staged < 0 || snapshot < 0)
        goto done;
    PayloadReplacement replacement = {.staged = staged, .snapshot = snapshot, .live = live, .buffer = buffer};
    result = safety_net_replace(apply_payload, &replacement);
done:
    if (staged >= 0)
        close(staged);
    if (snapshot >= 0)
        close(snapshot);
    if (root >= 0) {
        remove_entry(root, ".incoming", 0);
        remove_entry(root, ".snapshot", 0);
        close(root);
    }
    if (backup >= 0)
        close(backup);
    if (source >= 0)
        close(source);
    if (live >= 0)
        close(live);
    free(buffer);
    return result;
}

int safety_net_restore(const char *mounted, const char *incoming,
                       const char *backup_root, const char *title_id)
{
    if (!safety_net_valid_title(title_id) || pthread_mutex_lock(&restore_lock))
        return -1;
    int result = restore(mounted, incoming, backup_root, title_id);
    pthread_mutex_unlock(&restore_lock);
    return result;
}

int safety_net_remove_staging(const char *path)
{
    int fd = open(path, DIR_FLAGS);
    if (fd < 0)
        return -1;
    int result = clear_tree(fd, 0, 0);
    close(fd);
    return result ? -1 : rmdir(path);
}
