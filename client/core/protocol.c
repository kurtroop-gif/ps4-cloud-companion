#include "protocol.h"

#include <stdio.h>
#include <string.h>

#define JSMN_STATIC
#define JSMN_STRICT
#define JSMN_PARENT_LINKS
#include "vendor/jsmn/jsmn.h"

#define JSON_TOKENS 64

typedef struct {
    const char *text;
    jsmntok_t tokens[JSON_TOKENS];
    int count;
} JsonObject;

static int parse_object(JsonObject *object, const char *text)
{
    jsmn_parser parser;
    jsmn_init(&parser);
    object->text = text;
    object->count = jsmn_parse(&parser, text, strlen(text), object->tokens, JSON_TOKENS);
    if (object->count < 1 || object->tokens[0].type != JSMN_OBJECT)
        return -1;
    for (int i = 1; i < object->count; ++i)
        if (object->tokens[i].parent < 0)
            return -1;
    return 0;
}

static const jsmntok_t *get(const JsonObject *object, const char *key)
{
    const jsmntok_t *value = NULL;
    for (int i = 1; i + 1 < object->count; ++i) {
        const jsmntok_t *name = &object->tokens[i];
        if (name->parent == 0 && name->type == JSMN_STRING &&
            (size_t)(name->end - name->start) == strlen(key) &&
            memcmp(object->text + name->start, key, strlen(key)) == 0) {
            if (value || name->size != 1 || object->tokens[i + 1].parent != i)
                return NULL;
            value = &object->tokens[i + 1];
        }
    }
    return value;
}

static int get_string(const JsonObject *object, const char *key, char *out, size_t capacity)
{
    const jsmntok_t *token = get(object, key);
    if (!token || token->type != JSMN_STRING || (size_t)(token->end - token->start) >= capacity)
        return -1;
    size_t size = (size_t)(token->end - token->start);
    memcpy(out, object->text + token->start, size);
    out[size] = '\0';
    return 0;
}

static int digit(char ch)
{
    return ch >= '0' && ch <= '9';
}

static int get_uint(const JsonObject *object, const char *key, uint64_t *out)
{
    const jsmntok_t *token = get(object, key);
    if (!token || token->type != JSMN_PRIMITIVE || token->start >= token->end)
        return -1;
    uint64_t value = 0;
    for (int i = token->start; i < token->end; ++i) {
        char ch = object->text[i];
        if (!digit(ch) || value > (UINT64_MAX - (uint64_t)(ch - '0')) / 10)
            return -1;
        value = value * 10 + (uint64_t)(ch - '0');
    }
    *out = value;
    return 0;
}

static int token_char(unsigned char ch)
{
    return digit((char)ch) || (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z')
        || ch == '-' || ch == '_';
}

int protocol_token_valid(const char *token)
{
    if (strlen(token) != PROTOCOL_TOKEN_SIZE - 1)
        return 0;
    for (; *token; ++token)
        if (!token_char((unsigned char)*token))
            return 0;
    return 1;
}

static int title_valid(const char *title)
{
    if (strlen(title) != 9 || memcmp(title, "CUSA", 4))
        return 0;
    for (size_t i = 4; i < 9; ++i)
        if (!digit(title[i]))
            return 0;
    return 1;
}

static int append(char *out, size_t capacity, size_t *used, const char *data, size_t size)
{
    if (*used >= capacity || size >= capacity - *used)
        return -1;
    memcpy(out + *used, data, size);
    *used += size;
    out[*used] = '\0';
    return 0;
}

static int append_json_string(char *out, size_t capacity, size_t *used, const char *value)
{
    if (append(out, capacity, used, "\"", 1))
        return -1;
    for (const unsigned char *p = (const unsigned char *)value; *p; ++p) {
        char encoded[7];
        if (*p < 0x20) {
            snprintf(encoded, sizeof(encoded), "\\u%04x", (unsigned)*p);
        } else if (*p == '"' || *p == '\\') {
            encoded[0] = '\\';
            encoded[1] = (char)*p;
            encoded[2] = '\0';
        } else {
            encoded[0] = (char)*p;
            encoded[1] = '\0';
        }
        if (append(out, capacity, used, encoded, strlen(encoded)))
            return -1;
    }
    return append(out, capacity, used, "\"", 1);
}

int protocol_init_json(char *out, size_t capacity, const char *console_name)
{
    size_t used = 0;
    if (!console_name)
        return append(out, capacity, &used, "{}", 2);
    const char prefix[] = "{\"console_name\":";
    if (strlen(console_name) > 400 || append(out, capacity, &used, prefix, sizeof(prefix) - 1)
        || append_json_string(out, capacity, &used, console_name))
        return -1;
    return append(out, capacity, &used, "}", 1);
}

int protocol_parse_init(const char *json, Pairing *pairing)
{
    JsonObject object;
    Pairing parsed;
    if (parse_object(&object, json) || get_string(&object, "code", parsed.code, sizeof(parsed.code))
        || strlen(parsed.code) != 6
        || get_string(&object, "device_id", parsed.device_id, sizeof(parsed.device_id))
        || !protocol_token_valid(parsed.device_id))
        return -1;
    for (size_t i = 0; i < 6; ++i)
        if (!digit(parsed.code[i]))
            return -1;
    *pairing = parsed;
    return 0;
}

int protocol_poll_path(char *out, size_t capacity, const char *device_id)
{
    if (!protocol_token_valid(device_id))
        return -1;
    int written = snprintf(out, capacity, "/auth/poll?device_id=%s", device_id);
    return written >= 0 && (size_t)written < capacity ? 0 : -1;
}

PollStatus protocol_parse_poll(const char *json, char token[PROTOCOL_TOKEN_SIZE])
{
    JsonObject object;
    char status[8], candidate[PROTOCOL_TOKEN_SIZE];
    token[0] = '\0';
    if (parse_object(&object, json) || get_string(&object, "status", status, sizeof(status)))
        return POLL_INVALID;
    if (!strcmp(status, "pending"))
        return POLL_PENDING;
    if (strcmp(status, "linked") || get_string(&object, "api_token", candidate, sizeof(candidate))
        || !protocol_token_valid(candidate))
        return POLL_INVALID;
    memcpy(token, candidate, sizeof(candidate));
    return POLL_LINKED;
}

static int append_url_value(char *out, size_t capacity, size_t *used, const char *value)
{
    const char hex[] = "0123456789ABCDEF";
    for (const unsigned char *p = (const unsigned char *)value; *p; ++p) {
        char escaped[] = {'%', hex[*p >> 4], hex[*p & 15]};
        if (token_char(*p) || *p == '.' || *p == '~') {
            if (append(out, capacity, used, (const char *)p, 1))
                return -1;
        } else if (append(out, capacity, used, escaped, sizeof(escaped))) {
            return -1;
        }
    }
    return 0;
}

int protocol_upload_path(char *out, size_t capacity, const char *title_id, const char *game_name)
{
    if (!title_valid(title_id) || !*game_name || strlen(game_name) > 800)
        return -1;
    int written = snprintf(out, capacity, "/saves/upload?title_id=%s&game_name=", title_id);
    if (written < 0 || (size_t)written >= capacity)
        return -1;
    size_t used = (size_t)written;
    return append_url_value(out, capacity, &used, game_name);
}

int protocol_profiles_json(char *out, size_t capacity, const ConsoleProfile *profiles, size_t count)
{
    size_t used = 0;
    if (count > CONSOLE_PROFILE_LIMIT || append(out, capacity, &used, "[", 1))
        return -1;
    for (size_t i = 0; i < count; ++i) {
        char prefix[64];
        int length = snprintf(prefix, sizeof(prefix), "%s{\"ps4_user_id\":%u,\"ps4_user_name\":",
                              i ? "," : "", (unsigned)profiles[i].id);
        if (!profiles[i].id || !profiles[i].name[0] || length < 0 || (size_t)length >= sizeof(prefix)
            || append(out, capacity, &used, prefix, (size_t)length)
            || append_json_string(out, capacity, &used, profiles[i].name)
            || (profiles[i].account_id[0]
                && (append(out, capacity, &used, ",\"account_id\":", 14)
                    || append_json_string(out, capacity, &used, profiles[i].account_id)))
            || append(out, capacity, &used, "}", 1))
            return -1;
    }
    return append(out, capacity, &used, "]", 1);
}

int protocol_upload_metadata(char *path, size_t capacity, const SfoMetadata *metadata)
{
    if (!metadata || (!metadata->main_title[0] && !metadata->subtitle[0] && !metadata->dir_name[0]
                      && !metadata->profile.id))
        return 0;

    struct {
        const char *prefix;
        const char *value;
    } fields[] = {
        {"\"game_title\":", metadata->main_title},
        {"\"save_subtitle\":", metadata->subtitle},
        {"\"dir_name\":", metadata->dir_name},
        {"\"ps4_user_name\":", metadata->profile.name},
    };
    char json[2400];
    size_t used = 0;
    if (append(json, sizeof(json), &used, "{", 1))
        return -1;
    for (size_t i = 0; i < sizeof(fields) / sizeof(*fields); ++i) {
        if (!fields[i].value[0])
            continue;
        if ((used > 1 && append(json, sizeof(json), &used, ",", 1))
            || append(json, sizeof(json), &used, fields[i].prefix, strlen(fields[i].prefix))
            || append_json_string(json, sizeof(json), &used, fields[i].value))
            return -1;
    }
    if (metadata->profile.id) {
        char field[40];
        int length = snprintf(field, sizeof(field), "%s\"ps4_user_id\":%u",
                              used > 1 ? "," : "", (unsigned)metadata->profile.id);
        if (length < 0 || (size_t)length >= sizeof(field)
            || append(json, sizeof(json), &used, field, (size_t)length))
            return -1;
    }
    size_t path_size = strlen(path);
    return append(json, sizeof(json), &used, "}", 1)
        || append(path, capacity, &path_size, "&metadata=", sizeof("&metadata=") - 1)
        || append_url_value(path, capacity, &path_size, json) ? -1 : 0;
}

int protocol_private_http(const char *url)
{
    if (strncmp(url, "http://", 7))
        return 0;
    const char *cursor = url + 7;
    unsigned address[4] = {0};
    for (size_t octet = 0; octet < 4; ++octet) {
        unsigned length = 0;
        while (digit(*cursor) && length < 3) {
            address[octet] = 10 * address[octet] + (unsigned)(*cursor++ - '0');
            ++length;
        }
        if (!length || address[octet] > 255)
            return 0;
        if (octet < 3 && *cursor++ != '.')
            return 0;
    }
    if (*cursor == ':') {
        unsigned port = 0, length = 0;
        ++cursor;
        while (digit(*cursor) && length < 5) {
            port = 10 * port + (unsigned)(*cursor++ - '0');
            ++length;
        }
        if (!port || port > 65535)
            return 0;
    }
    if (*cursor && strcmp(cursor, "/"))
        return 0;
    return address[0] == 10 || (address[0] == 192 && address[1] == 168)
        || (address[0] == 172 && address[1] >= 16 && address[1] <= 31);
}

int protocol_parse_restore(const char *json, RestoreJob *job)
{
    JsonObject object;
    if (parse_object(&object, json) || get_uint(&object, "id", &job->id) || !job->id
        || get_uint(&object, "save_id", &job->save_id)
        || get_string(&object, "slot", job->slot, sizeof(job->slot)))
        return -1;
    job->title_id[0] = '\0';
    if (get(&object, "title_id") && (get_string(&object, "title_id", job->title_id, sizeof(job->title_id))
                                     || !title_valid(job->title_id)))
        return -1;
    job->account_id[0] = '\0';
    if (get(&object, "account_id")
        && (get_string(&object, "account_id", job->account_id, sizeof(job->account_id))
            || strspn(job->account_id, "0123456789abcdef") != 16
            || !strcmp(job->account_id, "0000000000000000") || !strcmp(job->account_id, "ffffffffffffffff")))
        return -1;
    return !job->slot[0] || !strcmp(job->slot, ".") || !strcmp(job->slot, "..")
        || strspn(job->slot, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_. -")
            != strlen(job->slot) ? -1 : 0;
}

int protocol_parse_upload(const char *json, UploadResult *result)
{
    JsonObject object;
    UploadResult parsed;
    if (parse_object(&object, json) || get_uint(&object, "id", &parsed.id) || !parsed.id
        || get_uint(&object, "size", &parsed.size)
        || get_string(&object, "title_id", parsed.title_id, sizeof(parsed.title_id))
        || !title_valid(parsed.title_id))
        return -1;
    *result = parsed;
    return 0;
}

int protocol_parse_client_release(const char *json, ClientRelease *release)
{
    JsonObject object;
    if (parse_object(&object, json)
        || get_string(&object, "latest_prx_version", release->version, sizeof(release->version))
        || get_string(&object, "latest_prx_sha256", release->sha256, sizeof(release->sha256))
        || !prx_digest_valid(release->sha256))
        return -1;
    return 0;
}
