#define _POSIX_C_SOURCE 200809L

#include "sync_state.h"
#include "../core/vendor/sha256/sha256.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#define HEX_DIGEST_SIZE (SHA256_BLOCK_SIZE * 2 + 1)

static void digest_text(const char *text, char out[HEX_DIGEST_SIZE])
{
    static const char digits[] = "0123456789abcdef";
    BYTE digest[SHA256_BLOCK_SIZE];
    SHA256_CTX ctx;
    sha256_init(&ctx);
    sha256_update(&ctx, (const BYTE *)text, strlen(text));
    sha256_final(&ctx, digest);
    for (size_t i = 0; i < sizeof(digest); ++i) {
        out[i * 2] = digits[digest[i] >> 4];
        out[i * 2 + 1] = digits[digest[i] & 15];
    }
    out[HEX_DIGEST_SIZE - 1] = '\0';
}

static int matches(void *context, const char *line)
{
    return !strcmp(line, context);
}

int sync_state_matches(const char *path, const char *record)
{
    char line[SYNC_STATE_LINE_SIZE];
    return platform_visit_text_lines(path, line, sizeof(line), matches, (void *)record);
}

typedef struct {
    const char *path;
    const char *record;
    size_t key_length;
    FILE *output;
} StateUpdate;

static int keep_other_records(void *context, const char *line)
{
    StateUpdate *update = context;
    if (!strrchr(line, ' ') || !strchr(line, '\n'))
        return -1;
    return strchr(line, ':') && strncmp(line, update->record, update->key_length)
        && fputs(line, update->output) == EOF ? -1 : 0;
}

static int update_state(void *context, FILE *output)
{
    StateUpdate *update = context;
    update->output = output;
    char line[SYNC_STATE_LINE_SIZE];
    if (platform_visit_text_lines(update->path, line, sizeof(line), keep_other_records, update))
        return -1;
    return fputs(update->record, output) == EOF ? -1 : 0;
}

int sync_state_write(const char *path, const char *record)
{
    const char *separator = strrchr(record, ' ');
    if (!separator)
        return -1;
    StateUpdate update = {.path = path, .record = record, .key_length = (size_t)(separator - record) + 1};
    return platform_publish_text(path, ".XXXXXX", 0, update_state, &update);
}

void sync_state_record(char record[SYNC_STATE_LINE_SIZE], const PlatformConfig *config,
                       const ConsoleProfile *profile, const char *title, const char *slot,
                       const char *source, uint64_t size, time_t mtime, long nanoseconds)
{
    char key[96], destination[PLATFORM_URL_SIZE + 128];
    snprintf(key, sizeof(key), "%08x:%s:%s", (unsigned)profile->id, title, slot);
    snprintf(destination, sizeof(destination), "%s\n%s\n%s", config->base_url,
             config->api_token, config->save_key);
    char target[HEX_DIGEST_SIZE], stamp[HEX_DIGEST_SIZE];
    digest_text(destination, target);
    char change[160];
    snprintf(change, sizeof(change), "%s %s %ju %jd %ld", target, source, (uintmax_t)size,
             (intmax_t)mtime, nanoseconds);
    digest_text(change, stamp);
    snprintf(record, SYNC_STATE_LINE_SIZE, "%s %s\n", key, stamp);
}
