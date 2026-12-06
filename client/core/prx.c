#include "prx.h"

#include <string.h>

int prx_digest_valid(const char *digest)
{
    return strspn(digest, "0123456789abcdef") == PRX_SHA256_SIZE - 1
        && digest[PRX_SHA256_SIZE - 1] == '\0';
}

int prx_elf_offset(const uint8_t header[32], size_t size, size_t *offset)
{
    if (size < 4 || size > PRX_MAX_SIZE)
        return -1;
    if (!memcmp(header, "\x7f" "ELF", 4)) {
        *offset = 0;
        return 0;
    }
    if (size < 32 || memcmp(header, "\x4f\x15\x3d\x1d", 4))
        return -1;

    /* OpenOrbis SELF stores the ELF after the 32-byte header and segment table. */
    size_t segments = header[24] | (size_t)header[25] << 8;
    *offset = 32 + segments * 32;
    return *offset <= size - 4 ? 0 : -1;
}
