#define _POSIX_C_SOURCE 200809L

#include "platform.h"

#include <errno.h>
#include <stdlib.h>
#include <unistd.h>

int platform_visit_text_lines(const char *path, char *line, size_t capacity,
                              TextLineVisitor visit, void *context)
{
    FILE *file = fopen(path, "r");
    if (!file)
        return errno == ENOENT ? 0 : -1;
    int result = 0;
    while (!result && fgets(line, (int)capacity, file))
        result = visit(context, line);
    if (ferror(file))
        result = -1;
    fclose(file);
    return result;
}

int platform_publish_text(const char *path, const char *temp_suffix, int durable,
                          TextFileWriter write, void *context)
{
    char temporary[PLATFORM_PATH_SIZE + 16];
    int length = snprintf(temporary, sizeof(temporary), "%s%s", path, temp_suffix);
    if (length < 0 || (size_t)length >= sizeof(temporary))
        return -1;
    int fd = mkstemp(temporary);
    if (fd < 0)
        return -1;
    FILE *file = fdopen(fd, "w");
    if (!file) {
        close(fd);
        unlink(temporary);
        return -1;
    }
    int result = write(context, file);
    if (!result && durable && (fflush(file) || fsync(fd)))
        result = -1;
    if (fclose(file))
        result = -1;
    if (!result && !rename(temporary, path))
        return 0;
    unlink(temporary);
    return result > 0 ? 0 : -1;
}
