#ifndef COMPANION_RESTORE_QUEUE_H
#define COMPANION_RESTORE_QUEUE_H

#include "../platform/platform.h"

int sync_cloud_restore(const PlatformConfig *config, uint64_t save_id, const char *staging_root);
/* Returns one when a restore was attempted. */
int sync_restore_pending(const PlatformConfig *config, const char *title, int32_t user,
                          const char *staging_root);

#endif
