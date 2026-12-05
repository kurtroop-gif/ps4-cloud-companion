#ifndef COMPANION_BACKUP_H
#define COMPANION_BACKUP_H

#include "../net/companion.h"
#include "../core/sfo.h"

/* Root holds param.sfo and the regular files to back up. */
int platform_backup(const PlatformConfig *config, UploadResult *result);

typedef struct {
    int fd;
    size_t size;
    SfoMetadata metadata;
} BackupSpool;

int platform_prepare_backup(const PlatformConfig *config, const SfoMetadata *provided, BackupSpool *spool);
int platform_upload_backup(const PlatformConfig *config, BackupSpool *spool, UploadResult *result);
void platform_discard_backup(BackupSpool *spool);

#endif
