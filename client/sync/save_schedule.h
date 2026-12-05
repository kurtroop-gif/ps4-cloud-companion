#ifndef COMPANION_SAVE_SCHEDULE_H
#define COMPANION_SAVE_SCHEDULE_H

#include <time.h>

enum {
    RESTORE_STARTUP_SECONDS = 30,
    BACKUP_STARTUP_SECONDS = 60,
    BACKUP_AFTER_RESTORE_SECONDS = 90,
    BACKUP_MOUNT_INTERVAL_SECONDS = 3,
};

int sync_elapsed(const struct timespec *start, const struct timespec *now, unsigned seconds);
int sync_backup_ready(const struct timespec *now, const struct timespec *next_scan,
                      int startup_ready, int restore_attempted);
unsigned sync_backup_cooldown_remaining(time_t now, time_t restored);
void sync_delay_backups(struct timespec *next_scan, const struct timespec *now);

#endif
