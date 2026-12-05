#ifndef COMPANION_NET_H
#define COMPANION_NET_H

#include "../core/aob_porter.h"
#include "../core/protocol.h"
#include "../platform/platform.h"

int companion_get_recovery_transfer(const PlatformConfig *config, char *packet, size_t capacity);
int companion_ack_recovery_transfer(const PlatformConfig *config, const char *id);
void companion_backup_recovery_key(const PlatformConfig *config);
int companion_register_profiles(const char *base_url, const char *token,
                                const ConsoleProfile *profiles, size_t count);
int companion_restore_pending(const char *base, const char *token, const char *title,
                              uint32_t user, RestoreJob *job);
int companion_restore_ack(const char *base, const char *token, uint64_t id, int success);
int companion_restore_package(const char *base, const char *token, uint64_t id,
                              HttpWrite write, void *context);
int companion_begin(const char *base_url, const char *name, Pairing *pairing);
PollStatus companion_poll(const char *base_url, const Pairing *pairing,
                          char token[PROTOCOL_TOKEN_SIZE]);
int companion_upload_source(const char *base_url, const char *token, const char *title_id,
                            const char *game_name, HttpRead read, void *context, size_t size,
                            const int *fd, const SfoMetadata *metadata, UploadResult *result);

int companion_find_cheats(const char *base_url, const AobTarget *target,
                          char *response, size_t capacity);

int companion_download_save(const char *base_url, const char *token, uint64_t save_id,
                            const char *title_id, HttpWrite write, void *context);

#endif
