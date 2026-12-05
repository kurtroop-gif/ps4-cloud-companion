#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "platform_ps4.h"



#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include <orbis/libkernel.h>

/* FreeBSD 9's PS4 wire ABI has 16-bit mode and link counts. The SDK's libc
 * headers use wider fields, moving the timestamps and file length. */
typedef struct {
    uint32_t device;
    uint32_t inode;
    uint16_t mode;
    uint16_t links;
    uint32_t uid;
    uint32_t gid;
    uint32_t special_device;
    struct timespec accessed;
    struct timespec modified;
    struct timespec changed;
    int64_t size;
    int64_t blocks;
    uint32_t block_size;
    uint32_t flags;
    uint32_t generation;
    uint32_t spare;
    struct timespec birth;
} Ps4KernelStat;

typedef union {
    Ps4KernelStat kernel;
    OrbisKernelStat sdk;
} Ps4StatBuffer;

_Static_assert(sizeof(Ps4KernelStat) == 120, "PS4 stat buffer size");
_Static_assert(offsetof(Ps4KernelStat, mode) == 8 && offsetof(Ps4KernelStat, modified) == 40
               && offsetof(Ps4KernelStat, size) == 72, "PS4 stat field offsets");

static void unpack_stat(const Ps4KernelStat *source, struct stat *info)
{
    memset(info, 0, sizeof(*info));
    info->st_dev = source->device;
    info->st_ino = source->inode;
    info->st_mode = source->mode;
    info->st_nlink = source->links;
    info->st_uid = source->uid;
    info->st_gid = source->gid;
    info->st_size = source->size;
    info->st_atim = source->accessed;
    info->st_mtim = source->modified;
    info->st_ctim = source->changed;
}

int platform_fstat(int fd, struct stat *info)
{
    Ps4StatBuffer buffer = {0};
    int32_t status = sceKernelFstat(fd, &buffer.sdk);
    if (status < 0) {
        errno = (int)((uint32_t)status & 0xffff);
        return -1;
    }
    unpack_stat(&buffer.kernel, info);
    return 0;
}

int platform_lstat(const char *path, struct stat *info)
{
    Ps4StatBuffer buffer = {0};
    if (!lstat(path, &buffer.sdk)) {
        unpack_stat(&buffer.kernel, info);
        return 0;
    }
    if (errno != ENOSYS)
        return -1;

    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    int result = platform_fstat(fd, info);
    int error = errno;
    close(fd);
    errno = error;
    return result;
}

/* PS4 file descriptors used by these callbacks belong to the single worker.
 * Use libkernel I/O and pass the position explicitly for each bounded chunk. */
static int seek_native(int fd, size_t offset)
{
    off_t position = sceKernelLseek(fd, (off_t)offset, SEEK_SET);
    if (position == (off_t)offset)
        return 0;
    errno = position < 0 ? (int)((uint64_t)position & 0xffff) : EIO;
    return -1;
}

static int native_io_error(size_t count)
{
    const uint32_t status = (uint32_t)count;
    errno = (status & UINT32_C(0xffff0000)) == UINT32_C(0x80020000)
        ? (int)(status & 0xffff) : EIO;
    return -1;
}

int platform_read_at(void *context, size_t offset, uint8_t *data, size_t size)
{
    int fd = *(const int *)context;
    if (size && seek_native(fd, offset))
        return -1;
    while (size) {
        size_t n = sceKernelRead(fd, data, size);
        if (n > size && (uint32_t)n == UINT32_C(0x80020004))
            continue;
        if (!n || n > size)
            return native_io_error(n);
        data += n;
        size -= n;
    }
    return 0;
}

int platform_write_at(void *context, size_t offset, const uint8_t *data, size_t size)
{
    int fd = *(const int *)context;
    if (size && seek_native(fd, offset))
        return -1;
    while (size) {
        size_t n = sceKernelWrite(fd, data, size);
        if (n > size && (uint32_t)n == UINT32_C(0x80020004))
            continue;
        if (!n || n > size)
            return native_io_error(n);
        data += n;
        size -= n;
    }
    return 0;
}

static int ensure_directory(const char *path)
{
    if (!mkdir(path, 0700))
        return 0;
    struct stat info;
    return errno == EEXIST && !stat(path, &info) && S_ISDIR(info.st_mode) ? 0 : -1;
}

int platform_ps4_prepare_dirs(void)
{
    if (ensure_directory(COMPANION_DIR)) {
        platform_log("Cannot create " COMPANION_DIR);
        return -1;
    }
    if (ensure_directory(COMPANION_TMP_DIR)) {
        platform_log("Cannot create " COMPANION_TMP_DIR);
        return -1;
    }
    return 0;
}

int platform_temp_fd(void)
{
    char path[] = COMPANION_TMP_DIR "/.upload.XXXXXX";
    int fd = mkstemp(path);
    if (fd >= 0 && unlink(path)) {
        close(fd);
        return -1;
    }
    return fd;
}
