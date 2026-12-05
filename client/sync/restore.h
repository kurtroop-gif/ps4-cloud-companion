#ifndef COMPANION_RESTORE_H
#define COMPANION_RESTORE_H

#include "../platform/platform.h"
#include "../core/protocol.h"
#include "save_schedule.h"

#define RESTORE_RETRY (-3)
#define RESTORE_TARGET_REQUIRED (-4)


typedef int (*RestoreApply)(void *context, const char *staged_directory, const char *title_id);

int platform_restore_job(const PlatformConfig *config, const RestoreJob *job,
                         const char *staging_root, RestoreApply apply, void *context);
int platform_restore_from_cloud(const PlatformConfig *config, uint64_t save_id,
                                const char *title_id, const char *staging_root,
                                RestoreApply apply, void *context);

#endif
