#ifndef COMPANION_MEM_PS4_H
#define COMPANION_MEM_PS4_H

#include "../../sync/cheats.h"

/* Takes a local file containing only the target module's .text bytes. */
int ps4_port_text_dump(const char *base_url, const char *dump_path, const AobTarget *target);

#endif
