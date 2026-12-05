#define _POSIX_C_SOURCE 200809L

#include "savedata_ps4_internal.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>

#include <orbis/libkernel.h>

enum { ICON_MAX_BYTES = 116736 };

/* A solid-color 228x128 RGB PNG for imports that omit the optional icon. */
static const uint8_t fallback_icon[] = {
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d,
    0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0xe4, 0x00, 0x00, 0x00, 0x80,
    0x08, 0x02, 0x00, 0x00, 0x00, 0x94, 0x50, 0x52, 0x96, 0x00, 0x00, 0x01,
    0x08, 0x49, 0x44, 0x41, 0x54, 0x78, 0xda, 0xed, 0xd2, 0x41, 0x09, 0x00,
    0x00, 0x08, 0x04, 0xc1, 0x0b, 0x62, 0x0c, 0x43, 0xd8, 0x3f, 0x91, 0x19,
    0x7c, 0x0a, 0x03, 0x93, 0x60, 0xd9, 0x54, 0x0f, 0xbc, 0x10, 0x09, 0x30,
    0x2b, 0x98, 0x15, 0xb3, 0x82, 0x59, 0xc1, 0xac, 0x98, 0x15, 0xcc, 0x0a,
    0x66, 0xc5, 0xac, 0x60, 0x56, 0x30, 0x2b, 0x66, 0x05, 0xb3, 0x82, 0x59,
    0x31, 0x2b, 0x98, 0x15, 0xcc, 0x8a, 0x59, 0xc1, 0xac, 0x60, 0x56, 0xcc,
    0x0a, 0x66, 0x05, 0xb3, 0x62, 0x56, 0x30, 0x2b, 0x98, 0x15, 0xb3, 0x82,
    0x59, 0x31, 0xab, 0x0a, 0x98, 0x15, 0xcc, 0x8a, 0x59, 0xc1, 0xac, 0x60,
    0x56, 0xcc, 0x0a, 0x66, 0x05, 0xb3, 0x62, 0x56, 0x30, 0x2b, 0x98, 0x15,
    0xb3, 0x82, 0x59, 0xc1, 0xac, 0x98, 0x15, 0xcc, 0x0a, 0x66, 0xc5, 0xac,
    0x60, 0x56, 0x30, 0x2b, 0x66, 0x05, 0xb3, 0x82, 0x59, 0x31, 0x2b, 0x98,
    0x15, 0xcc, 0x8a, 0x59, 0xc1, 0xac, 0x98, 0x55, 0x05, 0xcc, 0x0a, 0x66,
    0xc5, 0xac, 0x60, 0x56, 0x30, 0x2b, 0x66, 0x05, 0xb3, 0x82, 0x59, 0x31,
    0x2b, 0x98, 0x15, 0xcc, 0x8a, 0x59, 0xc1, 0xac, 0x60, 0x56, 0xcc, 0x0a,
    0x66, 0x05, 0xb3, 0x62, 0x56, 0x30, 0x2b, 0x98, 0x15, 0xb3, 0x82, 0x59,
    0xc1, 0xac, 0x98, 0x15, 0xcc, 0x0a, 0x66, 0xc5, 0xac, 0x60, 0x56, 0xcc,
    0x0a, 0x66, 0x05, 0xb3, 0x62, 0x56, 0x30, 0x2b, 0x98, 0x15, 0xb3, 0x82,
    0x59, 0xc1, 0xac, 0x98, 0x15, 0xcc, 0x0a, 0x66, 0xc5, 0xac, 0x60, 0x56,
    0x30, 0x2b, 0x66, 0x05, 0xb3, 0x82, 0x59, 0x31, 0x2b, 0x98, 0x15, 0xcc,
    0x8a, 0x59, 0xc1, 0xac, 0x60, 0x56, 0xcc, 0x0a, 0x66, 0x05, 0xb3, 0x62,
    0x56, 0x30, 0x2b, 0x66, 0x05, 0xb3, 0x82, 0x59, 0x31, 0x2b, 0x98, 0x15,
    0xcc, 0x8a, 0x59, 0xc1, 0xac, 0x60, 0x56, 0xcc, 0x0a, 0x66, 0x85, 0xab,
    0x05, 0x15, 0x7f, 0xb3, 0xee, 0xed, 0xbe, 0x31, 0x13, 0x00, 0x00, 0x00,
    0x00, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82,
};

static int valid_icon(const uint8_t *image, size_t length)
{
    static const uint8_t header[] = {
        0x89, 'P', 'N', 'G', 13, 10, 26, 10, 0, 0, 0, 13, 'I', 'H', 'D', 'R',
        0, 0, 0, 228, 0, 0, 0, 128, 8, 2, 0, 0, 0,
    };
    return length >= sizeof(header) + 4 && length <= ICON_MAX_BYTES
        && !memcmp(image, header, sizeof(header));
}

static int write_icon(const Ps4SaveMount *mount, const uint8_t *image, size_t length)
{
    OrbisSaveDataIcon icon = {.buf = (void *)image, .bufSize = length, .dataSize = length};
    int status = mount->api.save_icon(&mount->point, &icon);
    ps4_save_log_status("Restore sceSaveDataSaveIcon", status);
    if (status)
        return status;

    char path[sizeof(mount->path) + 32];
    int n = snprintf(path, sizeof(path), "%s/sce_sys/icon0.png", mount->path);
    if (n < 0 || (size_t)n >= sizeof(path))
        return -1;
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0) {
        ps4_save_log_status("Restore open mounted icon", fd);
        return -1;
    }
    uint8_t block[4096];
    struct stat info;
    status = -1;
    if (!platform_fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size == (off_t)length) {
        status = 0;
        for (size_t offset = 0; offset < length;) {
            size_t count = length - offset;
            if (count > sizeof(block))
                count = sizeof(block);
            if (platform_read_at(&fd, offset, block, count) || memcmp(block, image + offset, count)) {
                status = -1;
                break;
            }
            offset += count;
        }
    }
    if (sceKernelClose(fd) < 0)
        status = -1;
    ps4_save_log_status("Restore verify mounted icon", status);
    return status;
}

int ps4_restore_save_icon(const Ps4SaveMount *mount, const char *incoming)
{
    char path[PLATFORM_PATH_SIZE + 32];
    int n = snprintf(path, sizeof(path), "%s/sce_sys/icon0.png", incoming);
    if (n < 0 || (size_t)n >= sizeof(path))
        return -1;
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if ((uint32_t)fd == (UINT32_C(0x80020000) | ENOENT)) {
        platform_log_checkpoint("Restore: package has no icon; using built-in PNG");
        return write_icon(mount, fallback_icon, sizeof(fallback_icon));
    }
    if (fd < 0) {
        ps4_save_log_status("Restore open package icon", fd);
        return -1;
    }
    struct stat info;
    int status = -1;
    if (!platform_fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size > 0
        && (uint64_t)info.st_size <= ICON_MAX_BYTES) {
        size_t length = (size_t)info.st_size;
        void *image = mmap(NULL, length, PROT_READ, MAP_PRIVATE, fd, 0);
        if (image != MAP_FAILED) {
            if (valid_icon(image, length))
                status = write_icon(mount, image, length);
            else {
                platform_log_checkpoint("Restore: package icon format unsupported; using built-in PNG");
                status = write_icon(mount, fallback_icon, sizeof(fallback_icon));
            }
            munmap(image, length);
        }
    } else {
        platform_log_checkpoint("Restore: package icon size unsupported; using built-in PNG");
        status = write_icon(mount, fallback_icon, sizeof(fallback_icon));
    }
    sceKernelClose(fd);
    return status;
}


void ps4_report_restored_icon_cache(uint32_t user, const char *title, const char *slot)
{
    char path[160];
    int n = snprintf(path, sizeof(path), "/user/home/%08x/savedata_meta/user/%s/%s_icon0.png",
                     (unsigned)user, title, slot);
    if (n < 0 || (size_t)n >= sizeof(path))
        return;
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0) {
        ps4_save_log_status("Restore cached icon not readable after unmount", fd);
        return;
    }
    struct stat info;
    uint8_t header[33];
    int valid = !platform_fstat(fd, &info) && S_ISREG(info.st_mode)
        && info.st_size >= (off_t)sizeof(header) && info.st_size <= ICON_MAX_BYTES
        && !platform_read_at(&fd, 0, header, sizeof(header)) && valid_icon(header, sizeof(header));
    sceKernelClose(fd);
    platform_log_checkpoint(valid ? "Restore: system icon cache contains a valid PNG header"
                                  : "Restore: system icon cache did not contain the expected PNG header");
}
