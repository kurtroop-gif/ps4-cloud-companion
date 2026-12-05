#define _POSIX_C_SOURCE 200809L

#include "mem_ps4.h"
#include "../platform.h"

#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_TEXT_DUMP (128 * 1024 * 1024)

int ps4_port_text_dump(const char *base_url, const char *dump_path, const AobTarget *target)
{
    int fd = open(dump_path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return -1;
    struct stat info;
    if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_size <= 0 || info.st_size > MAX_TEXT_DUMP) {
        close(fd);
        return -1;
    }
    size_t size = (size_t)info.st_size;
    size_t ported;
    int result = platform_fetch_and_port_cheats_reader(base_url, platform_read_at, &fd,
                                                       size, target, NULL, &ported);
    close(fd);
    if (!result && ported)
        platform_notify("Cloud Companion: GoldHEN cheats exported");
    return result || !ported ? -1 : 0;
}

void platform_port_configured_dump(const PlatformConfig *config)
{
    SfoMetadata meta;
    const char *base = config->text_base;
    if (!*base || strspn(base, "0123456789abcdefABCDEF") != strlen(base)
        || platform_read_sfo("/app0/sce_sys/param.sfo", &meta)) {
        platform_log("Could not identify the local .text dump target.");
        return;
    }
    AobTarget target = {meta.title_id, config->text_version, meta.title, "eboot.bin",
                        (uint64_t)strtoull(base, NULL, 16)};
    if (ps4_port_text_dump(config->base_url, config->text_dump, &target))
        platform_log("No GoldHEN cheats exported for the configured .text dump.");
}
