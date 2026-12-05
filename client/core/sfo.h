#ifndef COMPANION_SFO_H
#define COMPANION_SFO_H

#include "crypto.h"

#define SFO_MAX_SIZE PS4CS_CHUNK_SIZE

typedef struct {
    uint32_t id;
    char name[65];
    char account_id[17];
} ConsoleProfile;

typedef struct {
    char title[801];
    char title_id[10];
    char main_title[129];
    char subtitle[129];
    char dir_name[33];
    char detail[1025];
    uint32_t user_param;
    int has_user_param;
    int has_title_id;
    ConsoleProfile profile;
    char account_id[17];
} SfoMetadata;

int sfo_parse(crypto_read_at read, void *context, size_t size, SfoMetadata *metadata);

int sfo_parse_save(crypto_read_at read, void *context, size_t size, const char *title_id,
                   SfoMetadata *metadata);

#endif
