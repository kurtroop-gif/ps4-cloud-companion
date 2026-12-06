#ifndef COMPANION_PROTOCOL_H
#define COMPANION_PROTOCOL_H

#include "prx.h"

#include <stddef.h>
#include <stdint.h>

#include "sfo.h"

#define PROTOCOL_TOKEN_SIZE 44
#define PROTOCOL_NAME_JSON_SIZE 640
#define PROTOCOL_UPLOAD_PATH_SIZE 9500
#define CONSOLE_PROFILE_LIMIT 16
#define PROTOCOL_PROFILE_JSON_SIZE 7680

typedef struct {
    char code[7];
    char device_id[PROTOCOL_TOKEN_SIZE];
} Pairing;

typedef enum { POLL_INVALID = -1, POLL_PENDING, POLL_LINKED, POLL_EXPIRED } PollStatus;

typedef struct {
    uint64_t id;
    uint64_t size;
    char title_id[10];
} UploadResult;

typedef struct {
    uint64_t id;
    uint64_t save_id;
    char title_id[10];
    char slot[32];
    char account_id[17];
} RestoreJob;

int protocol_private_http(const char *url);
int protocol_parse_client_release(const char *json, ClientRelease *release);
int protocol_parse_restore(const char *json, RestoreJob *job);
int protocol_token_valid(const char *token);
int protocol_profiles_json(char *out, size_t capacity, const ConsoleProfile *profiles, size_t count);
int protocol_init_json(char *out, size_t capacity, const char *console_name);
int protocol_parse_init(const char *json, Pairing *pairing);
int protocol_poll_path(char *out, size_t capacity, const char *device_id);
PollStatus protocol_parse_poll(const char *json, char token[PROTOCOL_TOKEN_SIZE]);
int protocol_upload_metadata(char *path, size_t capacity, const SfoMetadata *metadata);
int protocol_upload_path(char *out, size_t capacity, const char *title_id, const char *game_name);
int protocol_parse_upload(const char *json, UploadResult *result);

#endif
