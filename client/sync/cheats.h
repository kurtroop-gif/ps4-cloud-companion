#ifndef COMPANION_PLATFORM_CHEATS_H
#define COMPANION_PLATFORM_CHEATS_H

#include "../core/aob_porter.h"

/* With path == NULL, use /data/GoldHEN/cheats/json/<TITLE>_<VERSION>.json. */
int platform_port_cheats(const uint8_t *text, size_t size, const AobTarget *target,
                         const char *response, const char *path, size_t *ported);

int platform_fetch_and_port_cheats(const char *base_url, const uint8_t *text, size_t size,
                                   const AobTarget *target, const char *path, size_t *ported);

int platform_fetch_and_port_cheats_reader(const char *base_url, AobReadAt read, void *context,
                                          size_t size, const AobTarget *target,
                                          const char *path, size_t *ported);

#endif
