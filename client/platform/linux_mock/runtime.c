#define _POSIX_C_SOURCE 200809L

#include "../platform.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int platform_monotonic(struct timespec *now)
{
    return clock_gettime(CLOCK_MONOTONIC, now);
}

void platform_log(const char *message)
{
    fprintf(stderr, "%s\n", message);
}

void platform_notify(const char *message)
{
    platform_log(message);
}

int platform_temp_fd(void)
{
    char path[] = "/tmp/ps4-companion.XXXXXX";
    int fd = mkstemp(path);
    if (fd >= 0 && unlink(path)) {
        close(fd);
        return -1;
    }
    return fd;
}

int platform_random(uint8_t *data, size_t size)
{
    FILE *file = fopen("/dev/urandom", "rb");
    if (!file)
        return -1;
    size_t count = fread(data, 1, size, file);
    int closed = fclose(file);
    return count == size && closed == 0 ? 0 : -1;
}


void platform_log_checkpoint(const char *message)
{
    platform_log(message);
}
