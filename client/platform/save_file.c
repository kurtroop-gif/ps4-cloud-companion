#define _POSIX_C_SOURCE 200809L

#include "platform.h"

#include <fcntl.h>
#include <stdlib.h>
#include <unistd.h>

int platform_parse_sfo_fd(int fd, const char *title_id, SfoMetadata *metadata)
{
    struct stat info;
    if (platform_fstat(fd, &info) || !S_ISREG(info.st_mode)
        || info.st_size < 0 || info.st_size > SFO_MAX_SIZE)
        return -1;
    return sfo_parse_save(platform_read_at, &fd, (size_t)info.st_size, title_id, metadata);
}

int platform_read_save_sfo(const char *path, const char *title_id, SfoMetadata *metadata)
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    int result = platform_parse_sfo_fd(fd, title_id, metadata);
    close(fd);
    return result;
}

int platform_read_sfo(const char *path, SfoMetadata *metadata)
{
    return platform_read_save_sfo(path, NULL, metadata);
}

void platform_log_file_error(const char *operation, int error)
{
    char message[128];
    snprintf(message, sizeof(message), "%s failed (errno 0x%x)", operation, (unsigned)error);
    platform_log(message);
}

int platform_open_save_root(const char *path)
{
    return open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
}

int platform_close_file(int fd, int durable)
{
    int result = durable ? fsync(fd) : 0;
    return close(fd) || result ? -1 : 0;
}

int platform_make_restore_dir(const char *root, char *path, size_t capacity)
{
    int n = snprintf(path, capacity, "%s/.restore.XXXXXX", root);
    return n < 0 || (size_t)n >= capacity || !mkdtemp(path) ? -1 : 0;
}
