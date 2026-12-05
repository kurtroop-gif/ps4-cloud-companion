#include "aob_porter.h"

#include <inttypes.h>
#include <stdlib.h>
#include <string.h>

#include "aob.h"

#define JSMN_STATIC
#define JSMN_STRICT
#define JSMN_PARENT_LINKS
#include "vendor/jsmn/jsmn.h"

#define MAX_WRITES 64
#define WINDOW_SIZE (64u * 1024u)
#define MAX_RESPONSE (4u * 1024u * 1024u)
#define MAX_TOKENS 65536

static int digit(char ch)
{
    return ch >= '0' && ch <= '9';
}

int aob_target_valid(const AobTarget *target)
{
    if (strlen(target->title_id) != 9 || memcmp(target->title_id, "CUSA", 4)
        || strlen(target->version) != 5 || !*target->process || !*target->game_name)
        return 0;
    for (size_t i = 4; i < 9; ++i)
        if (!digit(target->title_id[i]))
            return 0;
    for (size_t i = 0; i < 5; ++i)
        if (i == 2 ? target->version[i] != '.' : !digit(target->version[i]))
            return 0;
    return 1;
}

static void json_string(FILE *output, const char *text)
{
    fputc('"', output);
    for (const unsigned char *p = (const unsigned char *)text; *p; ++p) {
        if (*p == '\\' || *p == '"')
            fputc('\\', output);
        if (*p < 32)
            fprintf(output, "\\u%04x", (unsigned)*p);
        else
            fputc(*p, output);
    }
    fputc('"', output);
}

static void begin_json(FILE *output, const AobTarget *target)
{
    fputs("{\"name\":", output);
    json_string(output, target->game_name);
    fputs(",\"id\":", output);
    json_string(output, target->title_id);
    fputs(",\"version\":", output);
    json_string(output, target->version);
    fputs(",\"process\":", output);
    json_string(output, target->process);
    fputs(",\"mods\":[", output);
}

static int hex_digit(char ch)
{
    if (digit(ch))
        return ch - '0';
    if (ch >= 'a' && ch <= 'f')
        return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F')
        return ch - 'A' + 10;
    return -1;
}

typedef struct {
    const uint8_t *text;
    size_t size;
    AobReadAt read;
    void *context;
    uint8_t *window;
    int failed;
} AobSource;

static int patch_location(AobSource *source, const AobWrite *write,
                          size_t *location, size_t *length)
{
    AobPattern pattern;
    size_t len = strlen(write->off);
    if (!len || len > 128 || len % 2 || strlen(write->on) != len
        || aob_compile(write->pattern, &pattern) || write->patch_offset > pattern.size
        || len / 2 > pattern.size - write->patch_offset)
        return -1;

    size_t fixed = 0;
    for (size_t i = 0; i < pattern.size; ++i)
        fixed += pattern.mask[i] != 0;
    if (fixed < 6)
        return -1;

    size_t match;
    if (source->read) {
        int result = aob_find_unique_reader(source->read, source->context, source->size,
                                            &pattern, source->window, WINDOW_SIZE, &match);
        if (result < 0)
            source->failed = 1;
        if (result != 1)
            return -1;
    } else {
        match = aob_find(source->text, source->size, &pattern);
        if (match == SIZE_MAX || aob_find(source->text + match + 1,
                                         source->size - match - 1, &pattern) != SIZE_MAX)
            return -1;
    }

    *location = match + write->patch_offset;
    *length = len / 2;
    uint8_t original[64];
    if (source->read) {
        if (source->read(source->context, *location, original, *length)) {
            source->failed = 1;
            return -1;
        }
    } else {
        memcpy(original, source->text + *location, *length);
    }
    for (size_t i = 0; i < len; i += 2) {
        int high = hex_digit(write->off[i]), low = hex_digit(write->off[i + 1]);
        if (!pattern.mask[write->patch_offset + i / 2] || high < 0 || low < 0
            || hex_digit(write->on[i]) < 0 || hex_digit(write->on[i + 1]) < 0
            || original[i / 2] != (uint8_t)(high * 16 + low))
            return -1;
    }
    return 0;
}

static int resolve(AobSource *source, const AobTarget *target,
                   const AobCheat *cheat, size_t offsets[MAX_WRITES])
{
    if (!cheat->count || cheat->count > MAX_WRITES)
        return -1;
    size_t lengths[MAX_WRITES];
    for (size_t i = 0; i < cheat->count; ++i) {
        if (patch_location(source, &cheat->writes[i], &offsets[i], &lengths[i])
            || offsets[i] > UINT64_MAX - target->text_base)
            return -1;
        for (size_t j = 0; j < i; ++j)
            if (offsets[j] < offsets[i] + lengths[i] && offsets[i] < offsets[j] + lengths[j])
                return -1;
    }
    return 0;
}

static void write_mod(FILE *output, const AobTarget *target, const AobCheat *cheat,
                      const size_t offsets[MAX_WRITES], size_t *ported,
                      const char *encoded_name, size_t encoded_size)
{
    if ((*ported)++)
        fputc(',', output);
    fputs("{\"name\":", output);
    if (encoded_name) {
        fputc('"', output);
        fwrite(encoded_name, 1, encoded_size, output);
        fputc('"', output);
    } else {
        json_string(output, cheat->name);
    }
    fputs(",\"type\":\"checkbox\",\"memory\":[", output);
    for (size_t i = 0; i < cheat->count; ++i) {
        if (i)
            fputc(',', output);
        fprintf(output, "{\"offset\":\"%" PRIX64 "\",\"on\":\"%s\",\"off\":\"%s\"}",
                target->text_base + offsets[i], cheat->writes[i].on, cheat->writes[i].off);
    }
    fputs("]}", output);
}

int aob_port_cheats(const uint8_t *text, size_t size, const AobTarget *target,
                    const AobCheat *cheats, size_t count, FILE *output, size_t *ported)
{
    *ported = 0;
    if (!aob_target_valid(target))
        return -1;
    AobSource source = {.text = text, .size = size};
    begin_json(output, target);
    for (size_t i = 0; i < count; ++i) {
        size_t offsets[MAX_WRITES];
        if (!resolve(&source, target, &cheats[i], offsets))
            write_mod(output, target, &cheats[i], offsets, ported, NULL, 0);
    }
    fputs("],\"credits\":[]}\n", output);
    return ferror(output) ? -1 : 0;
}

typedef struct {
    const char *json;
    const jsmntok_t *tokens;
    int count;
} Document;

static int equal(const Document *doc, int index, const char *value)
{
    if (index < 0 || doc->tokens[index].type != JSMN_STRING)
        return 0;
    const jsmntok_t *token = &doc->tokens[index];
    size_t len = (size_t)(token->end - token->start);
    return len == strlen(value) && !memcmp(doc->json + token->start, value, len);
}

static int next_token(const Document *doc, int token)
{
    int i = token + 1;
    while (i < doc->count && doc->tokens[i].start < doc->tokens[token].end)
        ++i;
    return i;
}

static int field(const Document *doc, int object, const char *key)
{
    if (object < 0 || doc->tokens[object].type != JSMN_OBJECT)
        return -1;
    int found = -1;
    for (int i = object + 1; i + 1 < doc->count && doc->tokens[i].parent == object;) {
        if (doc->tokens[i + 1].parent != i)
            return -1;
        if (equal(doc, i, key)) {
            if (found >= 0)
                return -1;
            found = i + 1;
        }
        i = next_token(doc, i + 1);
    }
    return found;
}

static int copy_string(const Document *doc, int index, char *out, size_t capacity)
{
    if (index < 0 || doc->tokens[index].type != JSMN_STRING)
        return -1;
    const jsmntok_t *token = &doc->tokens[index];
    size_t len = (size_t)(token->end - token->start);
    const char *data = doc->json + token->start;
    if (!len || len >= capacity || memchr(data, '\\', len))
        return -1;
    memcpy(out, data, len);
    out[len] = '\0';
    return 0;
}

static int unsigned_offset(const Document *doc, int index, size_t *value)
{
    if (index < 0 || doc->tokens[index].type != JSMN_PRIMITIVE)
        return -1;
    const jsmntok_t *token = &doc->tokens[index];
    if (token->end - token->start > 3)
        return -1;
    *value = 0;
    for (int i = token->start; i < token->end; ++i) {
        if (!digit(doc->json[i]))
            return -1;
        *value = *value * 10 + (size_t)(doc->json[i] - '0');
    }
    return 0;
}

typedef struct {
    char pattern[3 * AOB_MAX_PATTERN], on[129], off[129];
} WriteStrings;

static int response_mod(const Document *doc, int index, AobSource *source,
                        const AobTarget *target, FILE *output, size_t *ported, WriteStrings *strings)
{
    int payload = field(doc, index, "payload");
    int memory = field(doc, payload, "memory");
    int name = field(doc, index, "cheat_name");
    if (!equal(doc, field(doc, index, "status"), "aob_candidate")
        || !equal(doc, field(doc, payload, "type"), "checkbox")
        || !equal(doc, field(doc, payload, "process"), target->process)
        || memory < 0 || doc->tokens[memory].type != JSMN_ARRAY
        || name < 0 || doc->tokens[name].type != JSMN_STRING)
        return 0;

    AobWrite writes[MAX_WRITES];
    size_t count = 0;
    for (int i = memory + 1; i < doc->count && doc->tokens[i].parent == memory; i = next_token(doc, i)) {
        if (count == MAX_WRITES)
            return 0;
        int sig = field(doc, i, "signature");
        size_t patch_offset;
        WriteStrings *storage = &strings[count];
        if (copy_string(doc, field(doc, sig, "pattern"), storage->pattern, sizeof(storage->pattern))
            || copy_string(doc, field(doc, i, "on"), storage->on, sizeof(storage->on))
            || copy_string(doc, field(doc, i, "off"), storage->off, sizeof(storage->off))
            || unsigned_offset(doc, field(doc, sig, "patch_offset"), &patch_offset))
            return 0;
        writes[count++] = (AobWrite){storage->pattern, storage->on, storage->off, patch_offset};
    }

    size_t offsets[MAX_WRITES];
    AobCheat cheat = {.writes = writes, .count = count};
    if (resolve(source, target, &cheat, offsets))
        return 0;
    const jsmntok_t *label = &doc->tokens[name];
    const char *encoded_name = doc->json + label->start;
    size_t encoded_size = (size_t)(label->end - label->start);
    for (size_t i = 0; i < encoded_size; ++i)
        if ((unsigned char)encoded_name[i] < 32)
            return 0;
    write_mod(output, target, &cheat, offsets, ported, encoded_name, encoded_size);
    return 1;
}

static int port_response(AobSource *source, const AobTarget *target,
                      const char *response, FILE *output, size_t *ported)
{
    *ported = 0;
    size_t length = strlen(response);
    if (!aob_target_valid(target) || length > MAX_RESPONSE)
        return -1;
    jsmntok_t *tokens = malloc(MAX_TOKENS * sizeof(*tokens));
    WriteStrings *strings = malloc(MAX_WRITES * sizeof(*strings));
    int result = -1;
    if (!tokens || !strings)
        goto done;
    jsmn_parser parser;
    jsmn_init(&parser);
    int count = jsmn_parse(&parser, response, length, tokens, MAX_TOKENS);
    Document doc = {response, tokens, count};
    if (count < 1 || next_token(&doc, 0) != count
        || !equal(&doc, field(&doc, 0, "title_id"), target->title_id)
        || !equal(&doc, field(&doc, 0, "version"), target->version))
        goto done;
    int cheats = field(&doc, 0, "cheats");
    if (cheats < 0 || tokens[cheats].type != JSMN_ARRAY)
        goto done;
    begin_json(output, target);
    for (int i = cheats + 1; !source->failed && i < count && tokens[i].parent == cheats;
         i = next_token(&doc, i))
        response_mod(&doc, i, source, target, output, ported, strings);
    fputs("],\"credits\":[]}\n", output);
    result = source->failed || ferror(output) ? -1 : 0;
done:
    free(tokens);
    free(strings);
    return result;
}

int aob_port_response(const uint8_t *text, size_t size, const AobTarget *target,
                      const char *response, FILE *output, size_t *ported)
{
    AobSource source = {.text = text, .size = size};
    return port_response(&source, target, response, output, ported);
}

int aob_port_response_reader(AobReadAt read, void *context, size_t size, const AobTarget *target,
                             const char *response, FILE *output, size_t *ported)
{
    *ported = 0;
    uint8_t *window = malloc(WINDOW_SIZE);
    if (!window)
        return -1;
    AobSource source = {.size = size, .read = read, .context = context, .window = window};
    int result = port_response(&source, target, response, output, ported);
    free(window);
    return result;
}
