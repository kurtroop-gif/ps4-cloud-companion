#include "key_transfer.h"
#include "../net/companion.h"

#include <string.h>

static void wipe(void *buffer, size_t size)
{
    volatile unsigned char *bytes = buffer;
    while (size--)
        *bytes++ = 0;
}

int sync_apply_key_transfer(PlatformConfig *config, const char *config_path,
                            const char *state_path, const char *packet)
{
    const char *hex = "0123456789abcdef";
    if (strlen(packet) != 97 || packet[32] != '\n'
        || strspn(packet, hex) != 32 || strspn(packet + 33, hex) != 64)
        return -1;
    if (strcmp(config->save_key, packet + 33)) {
        if (platform_preserve_config(config_path))
            return -1;
        PlatformConfig updated = *config;
        memcpy(updated.save_key, packet + 33, sizeof(updated.save_key));
        updated.restore_save_id[0] = '\0';
        int saved = !platform_write_config(config_path, &updated);
        if (saved)
            *config = updated;
        wipe(&updated, sizeof(updated));
        if (!saved)
            return -1;
    }
    return platform_reset_sync_state(state_path);
}

int sync_receive_recovery_key(PlatformConfig *config, const char *config_path, const char *state_path)
{
    char packet[128] = {0};
    int status = companion_get_recovery_transfer(config, packet, sizeof(packet));
    int result = 0;
    if (status == 200) {
        if (sync_apply_key_transfer(config, config_path, state_path, packet)
            || companion_ack_recovery_transfer(config, packet))
            result = -1;
        else
            result = 1;
    }
    wipe(packet, sizeof(packet));
    return result;
}
