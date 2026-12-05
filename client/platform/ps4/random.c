#define _POSIX_C_SOURCE 200809L

#include "../platform.h"

#include <stdbool.h>
#include <stdio.h>
#include <orbis/Sysmodule.h>

#define sceRandomGetRandomNumber openorbis_random_stub
#include <orbis/Random.h>
#undef sceRandomGetRandomNumber

int32_t sceRandomGetRandomNumber(void *data, size_t size);

int platform_random(uint8_t *data, size_t size)
{
    static bool random_ready;
    if (!random_ready) {
        platform_log_checkpoint("Loading libSceRandom");
        int32_t status = sceSysmoduleIsLoaded(ORBIS_SYSMODULE_RANDOM);
        if (status < 0)
            status = sceSysmoduleLoadModule(ORBIS_SYSMODULE_RANDOM);
        if (status < 0) {
            char message[96];
            snprintf(message, sizeof(message), "libSceRandom load failed: 0x%08x", (unsigned)status);
            platform_log_checkpoint(message);
            return -1;
        }
        random_ready = true;
    }
    platform_log_checkpoint("Calling sceRandomGetRandomNumber");
    int32_t status = sceRandomGetRandomNumber(data, size);
    if (status) {
        char message[96];
        snprintf(message, sizeof(message), "sceRandomGetRandomNumber failed: 0x%08x", (unsigned)status);
        platform_log_checkpoint(message);
        return -1;
    }
    return 0;
}
