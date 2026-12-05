#define _POSIX_C_SOURCE 200809L

#include "platform.h"

#include <errno.h>
#include <unistd.h>

static int read_line(void *context, char *line, size_t capacity)
{
    FILE *file = context;
    return fgets(line, (int)capacity, file) ? 1 : ferror(file) ? -1 : 0;
}

int platform_read_config(const char *path, PlatformConfig *config)
{
    FILE *file = fopen(path, "r");
    if (!file)
        return -1;
    PlatformConfig parsed;
    int result = config_parse(read_line, file, &parsed);
    if (fclose(file))
        result = -1;
    if (!result)
        *config = parsed;
    return result;
}

static int write_config(void *context, FILE *output)
{
    return fputs(context, output) == EOF ? -1 : 0;
}

int platform_write_config(const char *path, const PlatformConfig *config)
{
    char data[6 * PLATFORM_PATH_SIZE];
    if (config_format(data, sizeof(data), config))
        return -1;
    return platform_publish_text(path, ".tmp.XXXXXX", 1, write_config, data);
}

int platform_config_missing(const char *path)
{
    struct stat info;
    return stat(path, &info) && errno == ENOENT;
}


int platform_reset_sync_state(const char *path)
{
    return unlink(path) && errno != ENOENT ? -1 : 0;
}
