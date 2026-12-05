#define _POSIX_C_SOURCE 200809L

#include "../platform.h"

#include <orbis/libkernel.h>

int platform_monotonic(struct timespec *now)
{
    return clock_gettime(CLOCK_MONOTONIC, now);
}

void platform_sleep_ms(unsigned milliseconds)
{
    sceKernelUsleep(milliseconds * 1000);
}
