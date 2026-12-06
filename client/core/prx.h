#ifndef COMPANION_PRX_H
#define COMPANION_PRX_H

#include <stddef.h>
#include <stdint.h>

#define PRX_MAX_SIZE (4u * 1024u * 1024u)
#define PRX_SHA256_SIZE 65

typedef struct {
    char version[32];
    char sha256[PRX_SHA256_SIZE];
} ClientRelease;

int prx_digest_valid(const char *digest);
int prx_elf_offset(const uint8_t header[32], size_t size, size_t *offset);

#endif
