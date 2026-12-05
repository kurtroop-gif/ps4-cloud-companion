#define _POSIX_C_SOURCE 200809L

#include "../platform.h"

#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

int platform_create_config(const char *path)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0)
        return -1;
    FILE *file = fdopen(fd, "w");
    if (!file) {
        close(fd);
        unlink(path);
        return -1;
    }
    int failed = fputs("# Enter the server URL before launching the plugin again.\n"
                       "base_url=" CONFIG_EXAMPLE_URL "\n"
                       "legacy_tls=0\n"
                       "poll_interval=5\n"
                       "api_token=\n"
                       "saves_root=\n", file) == EOF;
    if (fclose(file))
        failed = 1;
    if (failed)
        unlink(path);
    return failed ? -1 : 0;
}
