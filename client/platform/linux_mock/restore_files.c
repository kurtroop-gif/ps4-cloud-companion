#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "../../core/sav1.h"
#include "../../sync/restore.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define DIR_FLAGS (O_RDONLY | O_DIRECTORY | O_NOFOLLOW)

int platform_staging_open(PlatformStaging *stage, const char *path)
{
    stage->fd = open(path, DIR_FLAGS);
    return stage->fd >= 0 ? 0 : -1;
}

void platform_staging_close(PlatformStaging *stage)
{
    close(stage->fd);
}

int platform_staging_file(const PlatformStaging *stage, char *path)
{
    int parent = dup(stage->fd);
    if (parent < 0)
        return -1;

    char *part = path, *end;
    unsigned depth = 0;
    while ((end = strchr(part, '/'))) {
        *end = '\0';
        if (++depth > 16 || (mkdirat(parent, part, 0700) && errno != EEXIST)) {
            close(parent);
            return -1;
        }
        int next = openat(parent, part, DIR_FLAGS);
        close(parent);
        if (next < 0)
            return -1;
        parent = next;
        part = end + 1;
    }
    int file = openat(parent, part, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    close(parent);
    return file;
}


int platform_restore_startup_ready(void)
{
    const char *elapsed = getenv("COMPANION_MOCK_RESTORE_UPTIME");
    if (!elapsed)
        return 1;
    const struct timespec start = {0};
    const struct timespec now = {.tv_sec = strtol(elapsed, NULL, 10)};
    return sync_elapsed(&start, &now, RESTORE_STARTUP_SECONDS);
}
