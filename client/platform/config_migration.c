#define _POSIX_C_SOURCE 200809L

#include "platform.h"

#include <ctype.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int https_origin(const char *url)
{
    const char prefix[] = "https://";
    if (strncmp(url, prefix, sizeof(prefix) - 1))
        return 0;
    const unsigned char *host = (const unsigned char *)url + sizeof(prefix) - 1;
    if (!isalnum(*host) || !strchr((const char *)host, '.'))
        return 0;
    for (; *host; ++host)
        if (!isalnum(*host) && *host != '.' && *host != '-')
            return 0;
    return 1;
}

int platform_preserve_config(const char *path)
{
    char backup[PLATFORM_PATH_SIZE + 32];
    int n = snprintf(backup, sizeof(backup), "%s.pre-cloud.XXXXXX", path);
    if (n < 0 || (size_t)n >= sizeof(backup))
        return -1;
    FILE *input = fopen(path, "rb");
    if (!input)
        return -1;
    int fd = mkstemp(backup);
    FILE *output = fd < 0 ? NULL : fdopen(fd, "wb");
    int failed = output == NULL;
    if (output) {
        char buffer[1024];
        size_t size;
        while (!failed && (size = fread(buffer, 1, sizeof(buffer), input)) != 0)
            failed = fwrite(buffer, 1, size, output) != size;
        if (ferror(input) || fflush(output) || fsync(fd))
            failed = 1;
        if (fclose(output))
            failed = 1;
    } else if (fd >= 0) {
        close(fd);
    }
    if (fclose(input))
        failed = 1;
    if (failed && fd >= 0)
        unlink(backup);
    return failed ? -1 : 0;
}

int platform_config_migrate(const char *path, PlatformConfig *config)
{
    char marker[PLATFORM_PATH_SIZE + 16];
    int n = snprintf(marker, sizeof(marker), "%s.migrate", path);
    if (n < 0 || (size_t)n >= sizeof(marker))
        return -1;
    if (platform_config_missing(marker))
        return 0;

    PlatformConfig request;
    if (platform_read_config(marker, &request) || !https_origin(request.base_url)
        || strspn(config->save_key, "0123456789abcdefABCDEF") != 64)
        return -1;

    if (strcmp(config->base_url, request.base_url) || config->legacy_tls) {
        // Only the operator's destination is read from the marker. Keep the console's key.
        PlatformConfig migrated = *config;
        strcpy(migrated.base_url, request.base_url);
        memset(migrated.api_token, 0, sizeof(migrated.api_token));
        memset(migrated.restore_save_id, 0, sizeof(migrated.restore_save_id));
        migrated.legacy_tls = 0;
        if (platform_preserve_config(path) || platform_write_config(path, &migrated))
            return -1;
        *config = migrated;
    }
    // Keeping the marker on failure makes an interrupted migration retryable.
    return unlink(marker) ? -1 : 1;
}
