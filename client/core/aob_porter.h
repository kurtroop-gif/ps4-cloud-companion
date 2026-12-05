#ifndef COMPANION_AOB_PORTER_H
#define COMPANION_AOB_PORTER_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#include "aob.h"

typedef struct {
    const char *pattern, *on, *off;
    size_t patch_offset;
} AobWrite;

typedef struct {
    const char *name;
    const AobWrite *writes;
    size_t count;
} AobCheat;

typedef struct {
    const char *title_id, *version, *game_name, *process;
    uint64_t text_base; /* Module-relative offset of the supplied .text buffer. */
} AobTarget;

int aob_target_valid(const AobTarget *target);

/* Emits only mods whose every write has a unique, verified match. */
int aob_port_cheats(const uint8_t *text, size_t size, const AobTarget *target,
                    const AobCheat *cheats, size_t count, FILE *output, size_t *ported);

/* Reads the /cheats/search response and emits GoldHEN JSON for the given target. */
int aob_port_response(const uint8_t *text, size_t size, const AobTarget *target,
                      const char *response, FILE *output, size_t *ported);

int aob_port_response_reader(AobReadAt read, void *context, size_t size, const AobTarget *target,
                             const char *response, FILE *output, size_t *ported);

#endif
