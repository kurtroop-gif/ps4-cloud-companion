#ifndef COMPANION_PS4_FILES_H
#define COMPANION_PS4_FILES_H

#include <stddef.h>

typedef struct {
    char bytes[4096];
    size_t used;
    size_t cursor;
} Ps4DirectoryBatch;

int ps4_next_dir_name(int fd, Ps4DirectoryBatch *batch, const char **name);

#endif
