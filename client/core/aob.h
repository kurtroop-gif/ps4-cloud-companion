#ifndef COMPANION_AOB_H
#define COMPANION_AOB_H

#include <stddef.h>
#include <stdint.h>

#define AOB_MAX_PATTERN 256

typedef struct {
    size_t size;
    uint8_t bytes[AOB_MAX_PATTERN];
    uint8_t mask[AOB_MAX_PATTERN];
} AobPattern;

/* Tokens are two hex digits or ??, separated by ASCII whitespace. */
int aob_compile(const char *text, AobPattern *pattern);
/* Returns the first match offset, or SIZE_MAX. */
size_t aob_find(const uint8_t *buffer, size_t size, const AobPattern *pattern);

typedef int (*AobReadAt)(void *context, size_t offset, uint8_t *data, size_t size);
/* Returns 1 for a unique match, 0 for no unique match, and -1 on read error. */
int aob_find_unique_reader(AobReadAt read, void *context, size_t size, const AobPattern *pattern,
                            uint8_t *window, size_t capacity, size_t *location);

#endif
