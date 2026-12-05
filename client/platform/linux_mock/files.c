#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "../../core/sav1.h"



#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>


int platform_fstat(int fd, struct stat *info)
{
    return fstat(fd, info);
}

int platform_lstat(const char *path, struct stat *info)
{
    return lstat(path, info);
}


int platform_save_dirs(const char *root, DirectoryVisitor visit, void *context)
{
    DIR *dir = opendir(root);
    if (!dir)
        return -1;
    int result = 0;
    for (;;) {
        const char *name;
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            result = errno ? -1 : 0;
            break;
        }
        name = entry->d_name;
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
    int closed = closedir(dir);
    if (result)
        errno = error;
    else if (closed)
        result = -1;
    return result;
}


int platform_read_at(void *context, size_t offset, uint8_t *data, size_t size)
{
    int fd = *(const int *)context;
    while (size) {
        ssize_t n = pread(fd, data, size, (off_t)offset);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        data += n;
        offset += (size_t)n;
        size -= (size_t)n;
    }
    return 0;
}

int platform_write_at(void *context, size_t offset, const uint8_t *data, size_t size)
{
    int fd = *(const int *)context;
    while (size) {
        ssize_t n = pwrite(fd, data, size, (off_t)offset);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        data += n;
        offset += (size_t)n;
        size -= (size_t)n;
    }
    return 0;
}

int platform_open_save_entry(int parent, const char *root_path, const char *relative, const char *name)
{
    (void)root_path;
    (void)relative;
    return openat(parent, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
}

int platform_walk_entries(int fd, const char *path, FileEntryVisitor visit, void *context)
{
    DIR *dir = fdopendir(fd);
    if (!dir) {
        platform_log_file_error("Backup: fdopendir", errno);
        close(fd);
        return -1;
    }
    int result = 0;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            if (errno) {
                platform_log_file_error("Backup: readdir", errno);
                result = -1;
            }
            break;
        }
        result = visit(context, fd, path, entry->d_name);
        if (result)
            break;
    }
    int closed = closedir(dir);
    if (closed && !result) {
        platform_log_file_error("Backup: closing save directory", errno);
        return -1;
    }
    return result;
}
