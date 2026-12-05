#ifndef COMPANION_SCAN_H
#define COMPANION_SCAN_H

#include "../platform/platform.h"

int sync_scan_profile(const PlatformConfig *config, const char *state_path, const ConsoleProfile *profile,
                      const atomic_bool *stopping, int report, struct timespec *last_mount);

#endif
