#define _POSIX_C_SOURCE 200809L

#include "files.h"
#include "../platform.h"
#include "../../core/sav1.h"

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>
#include <orbis/libkernel.h>

int ps4_next_dir_name(int fd, Ps4DirectoryBatch *batch, const char **name)
{
    enum { NAME_OFFSET = 8 };
    for (;;) {
        if (batch->cursor == batch->used) {
            int32_t count = sceKernelGetdents(fd, batch->bytes, (int)sizeof(batch->bytes));
            if ((uint32_t)count == UINT32_C(0x80020004))
                continue;
            if (count <= 0) {
                if (count < 0) {
                    char message[96];
                    snprintf(message, sizeof(message), "Directory scan: sceKernelGetdents failed (0x%08x)",
                             (unsigned)count);
                    platform_log(message);
                }
                return count < 0 ? -1 : 0;
            }
            if ((size_t)count > sizeof(batch->bytes))
                break;
            batch->used = (size_t)count;
            batch->cursor = 0;
        }

        size_t remaining = batch->used - batch->cursor;
        if (remaining < NAME_OFFSET)
            break;
        const char *record = batch->bytes + batch->cursor;
        uint32_t inode;
        uint16_t length;
        memcpy(&inode, record, sizeof(inode));
        memcpy(&length, record + 4, sizeof(length));
        if (length < NAME_OFFSET || length > remaining)
            break;
        batch->cursor += length;
        if (!inode)
            continue;
        size_t name_length = (unsigned char)record[7];
        if (!name_length || NAME_OFFSET + name_length >= length
            || record[NAME_OFFSET + name_length] != '\0'
            || memchr(record + NAME_OFFSET, '\0', name_length))
            break;
        *name = record + NAME_OFFSET;
        return 1;
    }
    platform_log("Directory scan: malformed PS4 directory record");
    return -1;
}

int platform_save_dirs(const char *root, DirectoryVisitor visit, void *context)
{
    int fd = sceKernelOpen(root, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, 0);
    if (fd < 0) {
        errno = (int)((uint32_t)fd & 0xffff);
        return -1;
    }
    Ps4DirectoryBatch batch = {0};
    int result = 0;
    for (;;) {
        const char *name;
        result = ps4_next_dir_name(fd, &batch, &name);
        if (result <= 0)
            break;
        result = 0;
        if (strchr(name, '/') || !strcmp(name, ".") || !strcmp(name, ".."))
            continue;
        char path[PLATFORM_PATH_SIZE];
        int length = snprintf(path, sizeof(path), "%s/%s", root, name);
        struct stat info;
        if (length < 0 || (size_t)length >= sizeof(path) || platform_lstat(path, &info) != 0) {
            result = -1;
            break;
        }
        if (S_ISDIR(info.st_mode) && (result = visit(context, name)) != 0)
            break;
    }
    int error = errno;
    int closed = close(fd);
    if (result)
        errno = error;
    else if (closed)
        result = -1;
    return result;
}

static int same_save_directory(int fd, const char *path)
{
    struct stat expected, actual;
    if (platform_fstat(fd, &expected))
        return -1;
    int32_t current = sceKernelOpen(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, 0);
    if (current < 0) {
        errno = (int)((uint32_t)current & 0xffff);
        return -1;
    }
    int result = platform_fstat(current, &actual);
    int error = errno;
    close(current);
    if (result) {
        errno = error;
        return -1;
    }
    if (!S_ISDIR(actual.st_mode) || actual.st_dev != expected.st_dev
        || actual.st_ino != expected.st_ino) {
        errno = ESTALE;
        return -1;
    }
    return 0;
}


int platform_open_save_entry(int parent, const char *root_path, const char *relative, const char *name)
{
    (void)name;
    char absolute[PLATFORM_PATH_SIZE + PACKER_PATH_MAX + 1];
    int length = snprintf(absolute, sizeof(absolute), "%s/%s", root_path, relative);
    if (length < 0 || (size_t)length >= sizeof(absolute)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    char *slash = strrchr(absolute, '/');
    *slash = '\0';
    const char *directory = *absolute ? absolute : "/";
    if (same_save_directory(parent, directory))
        return -1;
    *slash = '/';
    // The game process can open its mounted files by path. openat is denied.
    int32_t fd = sceKernelOpen(absolute, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0) {
        errno = (int)((uint32_t)fd & 0xffff);
        return -1;
    }
    *slash = '\0';
    if (same_save_directory(parent, directory)) {
        int error = errno;
        close(fd);
        errno = error;
        return -1;
    }
    return fd;
}

int platform_walk_entries(int fd, const char *path, FileEntryVisitor visit, void *context)
{
    Ps4DirectoryBatch batch = {0};
    const char *name;
    int result;
    while ((result = ps4_next_dir_name(fd, &batch, &name)) > 0)
        if ((result = visit(context, fd, path, name)) != 0)
            break;
    int closed = close(fd);
    if (closed && !result) {
        platform_log_file_error("Backup: closing save directory", errno);
        return -1;
    }
    return result;
}
