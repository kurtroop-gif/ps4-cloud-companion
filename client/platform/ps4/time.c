#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "../../sync/restore.h"
#include "platform_ps4.h"

#include <orbis/libkernel.h>

int platform_monotonic(struct timespec *now)
{
    return clock_gettime(CLOCK_MONOTONIC, now);
}

void platform_sleep_ms(unsigned milliseconds)
{
    sceKernelUsleep(milliseconds * 1000);
}


static struct timespec restore_started;
static int restore_clock_available;

void platform_ps4_start_restore_clock(void)
{
    restore_clock_available = !platform_monotonic(&restore_started);
    if (!restore_clock_available)
        platform_log_checkpoint("Restore: startup clock unavailable");
}

int platform_savedata_startup_elapsed(unsigned seconds)
{
    struct timespec now;
    return restore_clock_available && !platform_monotonic(&now)
        && sync_elapsed(&restore_started, &now, seconds);
}


int platform_restore_startup_ready(void)
{
    return platform_savedata_startup_elapsed(RESTORE_STARTUP_SECONDS);
}
