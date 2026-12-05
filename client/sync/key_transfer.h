#ifndef COMPANION_KEY_TRANSFER_H
#define COMPANION_KEY_TRANSFER_H

#include "../core/config.h"

/* Persist a verified recovery packet and invalidate the previous key's sync state. */
int sync_apply_key_transfer(PlatformConfig *config, const char *config_path,
                            const char *state_path, const char *packet);
int sync_receive_recovery_key(PlatformConfig *config, const char *config_path, const char *state_path);

#endif
