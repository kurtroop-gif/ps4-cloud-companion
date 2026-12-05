#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "../../core/sav1.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <orbis/libkernel.h>

#define DIR_FLAGS (O_RDONLY | O_DIRECTORY | O_NOFOLLOW)

int platform_staging_open(PlatformStaging *stage, const char *path)
{
    stage->path = path;
    return 0;
}

void platform_staging_close(PlatformStaging *stage)
{
    (void)stage;
}

int platform_staging_file(const PlatformStaging *stage, char *path)
{
    const char *root = stage->path;
    char full[PLATFORM_PATH_SIZE + PACKER_PATH_MAX + 32];
    int n = snprintf(full, sizeof(full), "%s/%s", root, path);
    if (n < 0 || (size_t)n >= sizeof(full))
        return -1;
    unsigned depth = 0;
    for (char *end = strchr(full + strlen(root) + 1, '/'); end; end = strchr(end + 1, '/')) {
        *end = '\0';
        if (++depth > 16 || (mkdir(full, 0700) && errno != EEXIST))
            return -1;
        int dir = sceKernelOpen(full, DIR_FLAGS, 0);
        if (dir < 0)
            return -1;
        sceKernelClose(dir);
        *end = '/';
    }
    return sceKernelOpen(full, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
}
