#ifndef COMPANION_SYNC_STATE_H
#define COMPANION_SYNC_STATE_H

#include "../platform/platform.h"

#define SYNC_STATE_LINE_SIZE 164

void sync_state_record(char record[SYNC_STATE_LINE_SIZE], const PlatformConfig *config,
                       const ConsoleProfile *profile, const char *title, const char *slot,
                       const SaveSlotStamp *stamp);
typedef int (*SyncBackupAttempt)(void *context);
/* 1: uploaded and recorded, 0: unchanged or skipped, <0: failure. */
int sync_backup_if_changed(const char *path, const char *record, SyncBackupAttempt attempt, void *context);
int sync_state_matches(const char *path, const char *record);
int sync_state_write(const char *path, const char *record);

#endif
