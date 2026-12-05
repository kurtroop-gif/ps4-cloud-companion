#define _POSIX_C_SOURCE 200809L

#include "platform_ps4.h"
#include "files.h"
#include "../platform.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <orbis/libkernel.h>

int platform_savedata_fingerprint(const char *title, char fingerprint[65])
{
    char keystone[PLATFORM_PATH_SIZE];
    snprintf(keystone, sizeof(keystone), "/user/appmeta/%s/keystone", title);
    unsigned char data[96];
    int error = 0;
    int fd = open(keystone, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd >= 0) {
        struct stat info;
        if (!platform_fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size == sizeof(data)
            && !platform_read_at(&fd, 0, data, sizeof(data))
            && !memcmp(data, "keystone", 8)) {
            // The existing passcode digest is the fingerprint. Hashing the whole file would change it.
            static const char hex[] = "0123456789ABCDEF";
            for (size_t i = 0; i < 32; ++i) {
                fingerprint[i * 2] = hex[data[32 + i] >> 4];
                fingerprint[i * 2 + 1] = hex[data[32 + i] & 15];
            }
            fingerprint[64] = 0;
            close(fd);
            return 0;
        }
        error = EINVAL;
        close(fd);
    } else {
        error = errno;
    }
    char path[] = COMPANION_DIR "/fingerprints/CUSA00000";
    memcpy(path + sizeof(path) - 10, title, 9);
    fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return error;
    struct stat info;
    ssize_t count = -1;
    if (!platform_fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size >= 64 && info.st_size <= 66)
        count = read(fd, fingerprint, 64);
    close(fd);
    fingerprint[64] = '\0';
    return count == 64 && strspn(fingerprint, "0123456789abcdefABCDEF") == 64 ? 0 : EINVAL;
}

void platform_savedata_root(char root[64], uint32_t user)
{
    snprintf(root, 64, "/user/home/%08x/savedata", (unsigned)user);
}

int platform_savedata_visit_apps(DirectoryVisitor visit, void *context)
{
    return platform_save_dirs("/user/appmeta", visit, context);
}

int platform_savedata_visit_images(uint32_t user, const char *root, const char *title,
                                   int fingerprint_error, int report, const atomic_bool *stopping,
                                   SaveImageVisitor visit, void *context)
{
    char directory[PLATFORM_PATH_SIZE];
    int n = snprintf(directory, sizeof(directory), "%s/%s", root, title);
    if (n < 0 || (size_t)n >= sizeof(directory))
        return 0;
    int fd = sceKernelOpen(directory, O_RDONLY | O_DIRECTORY | O_NOFOLLOW, 0);
    if (fd < 0) {
        if (report) {
            char message[112];
            snprintf(message, sizeof(message), "Save catalog user %08x %s open: 0x%08x",
                     (unsigned)user, title, (unsigned)fd);
            platform_log(message);
        }
        return 0;
    }
    int status = 0;
    Ps4DirectoryBatch batch = {0};
    const char *name;
    int next = 0;
    while (!atomic_load(stopping) && (next = ps4_next_dir_name(fd, &batch, &name)) > 0) {
        if (strncmp(name, "sdimg_", 6))
            continue;
        const char *slot = name + 6;
        if (!*slot || strlen(slot) >= 32 || strpbrk(slot, "/\\:\r\n"))
            continue;
        if (fingerprint_error) {
            char message[128];
            snprintf(message, sizeof(message), "Save sync user %08x %s/%s: keystone unavailable (errno 0x%x)",
                     (unsigned)user, title, slot, (unsigned)fingerprint_error);
            platform_log(message);
            continue;
        }
        char path[PLATFORM_PATH_SIZE];
        int length = snprintf(path, sizeof(path), "%s/%s", directory, name);
        struct stat info;
        if (length < 0 || (size_t)length >= sizeof(path) || platform_lstat(path, &info)
            || !S_ISREG(info.st_mode) || info.st_size <= 0)
            continue;
        status = visit(context, slot, (uint64_t)info.st_size, info.st_mtim.tv_sec, info.st_mtim.tv_nsec);
        if (status)
            break;
    }
    close(fd);
    return status ? status : next < 0 ? -1 : 0;
}
