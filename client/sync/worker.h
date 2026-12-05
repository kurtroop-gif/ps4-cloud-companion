#ifndef COMPANION_WORKER_H
#define COMPANION_WORKER_H

#include "../platform/platform.h"

void sync_worker_run(const char *config_path, const char *staging_root, const char *state_path,
                     PlatformConfig *config, const atomic_bool *stopping);

#endif
