#ifndef COMPANION_BACKUP_H
#define COMPANION_BACKUP_H

#include "../net/companion.h"
#include "../core/sfo.h"

/* Root holds param.sfo and the regular files to back up. */
int platform_backup(const PlatformConfig *config, UploadResult *result);

int platform_backup_with_metadata(const PlatformConfig *config, const SfoMetadata *metadata,
                                  UploadResult *result);

#endif
