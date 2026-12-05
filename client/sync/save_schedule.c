#include "save_schedule.h"

int sync_elapsed(const struct timespec *start, const struct timespec *now, unsigned seconds)
{
    double elapsed = difftime(now->tv_sec, start->tv_sec);
    return elapsed > seconds || (elapsed == seconds && now->tv_nsec >= start->tv_nsec);
}

int sync_backup_ready(const struct timespec *now, const struct timespec *next_scan,
                      int startup_ready, int restore_attempted)
{
    return startup_ready && !restore_attempted && sync_elapsed(next_scan, now, 0);
}

void sync_delay_backups(struct timespec *next_scan, const struct timespec *now)
{
    *next_scan = *now;
    next_scan->tv_sec += BACKUP_AFTER_RESTORE_SECONDS;
}


unsigned sync_backup_cooldown_remaining(time_t now, time_t restored)
{
    double elapsed = difftime(now, restored);
    if (elapsed < 0)
        return BACKUP_AFTER_RESTORE_SECONDS;
    if (elapsed > BACKUP_AFTER_RESTORE_SECONDS)
        return 0;
    // Whole-second wall time should never round the remaining delay down.
    return BACKUP_AFTER_RESTORE_SECONDS + 1 - (unsigned)elapsed;
}
