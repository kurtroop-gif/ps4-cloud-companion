#include "sfo.h"

#include <string.h>

static uint16_t le16(const uint8_t *b)
{
    return (uint16_t)(b[0] | (uint16_t)b[1] << 8);
}

static uint32_t le32(const uint8_t *b)
{
    return (uint32_t)le16(b) | (uint32_t)le16(b + 2) << 16;
}

static int parse_sfo(crypto_read_at read, void *context, size_t size, const char *title_id,
                     SfoMetadata *metadata)
{
    uint8_t header[20];
    if (size < sizeof(header) || size > SFO_MAX_SIZE || read(context, 0, header, sizeof(header))
        || memcmp(header, "\0PSF", 4) || le32(header + 4) != 0x101)
        return -1;

    size_t keys = le32(header + 8), values = le32(header + 12), count = le32(header + 16);
    if (keys < sizeof(header) || keys > values || values > size
        || count > 256 || count > (keys - sizeof(header)) / 16)
        return -1;

    SfoMetadata parsed = {0};
    for (size_t i = 0; i < count; ++i) {
        uint8_t entry[16], key[sizeof("SAVEDATA_LIST_PARAM")] = {0};
        if (read(context, sizeof(header) + i * sizeof(entry), entry, sizeof(entry)))
            return -1;
        size_t offset = le16(entry), length = le32(entry + 4);
        size_t max = le32(entry + 8), relative = le32(entry + 12);
        if (offset >= values - keys || relative > size - values
            || max > size - values - relative || length > max)
            return -1;
        size_t key_size = values - keys - offset;
        if (key_size > sizeof(key))
            key_size = sizeof(key);
        if (read(context, keys + offset, key, key_size))
            return -1;
        if (!memchr(key, 0, key_size))
            continue;

        char *target = NULL;
        size_t capacity = 0;
        if (!strcmp((const char *)key, "TITLE")) {
            target = parsed.title;
            capacity = sizeof(parsed.title);
        } else if (!strcmp((const char *)key, "TITLE_ID")) {
            target = parsed.title_id;
            capacity = sizeof(parsed.title_id);
        } else if (!strcmp((const char *)key, "MAINTITLE")) {
            target = parsed.main_title;
            capacity = sizeof(parsed.main_title);
        } else if (!strcmp((const char *)key, "SUBTITLE")) {
            target = parsed.subtitle;
            capacity = sizeof(parsed.subtitle);
        } else if (title_id && !strcmp((const char *)key, "DETAIL")) {
            target = parsed.detail;
            capacity = sizeof(parsed.detail);
        } else if (title_id && !strcmp((const char *)key, "SAVEDATA_LIST_PARAM")) {
            uint8_t value[4];
            if (parsed.has_user_param || le16(entry + 2) != 0x0404 || length != sizeof(value)
                || read(context, values + relative, value, sizeof(value)))
                return -1;
            parsed.user_param = le32(value);
            parsed.has_user_param = 1;
            continue;
        } else if (title_id && !strcmp((const char *)key, "ACCOUNT_ID")) {
            uint8_t account[8];
            if (parsed.account_id[0] || le16(entry + 2) != 4 || length != sizeof(account)
                || read(context, values + relative, account, sizeof(account)))
                return -1;
            static const char hex[] = "0123456789abcdef";
            for (size_t digit = 0; digit < sizeof(account); ++digit) {
                uint8_t byte = account[sizeof(account) - 1 - digit];
                parsed.account_id[digit * 2] = hex[byte >> 4];
                parsed.account_id[digit * 2 + 1] = hex[byte & 15];
            }
            continue;
        } else if (!strcmp((const char *)key, "SAVEDATA_DIRECTORY")) {
            target = parsed.dir_name;
            capacity = sizeof(parsed.dir_name);
        } else {
            continue;
        }
        if (title_id && !length && (target == parsed.main_title || target == parsed.subtitle || target == parsed.detail))
            continue;
        if (*target || le16(entry + 2) != 0x0204
            || length < (target == parsed.title || target == parsed.title_id ? 2u : 1u) || length > capacity
            || read(context, values + relative, (uint8_t *)target, length)
            || target[length - 1] || memchr(target, 0, length - 1))
            return -1;
    }
    parsed.has_title_id = parsed.title_id[0] != '\0';
    if (title_id) {
        if (parsed.title_id[0] && strcmp(parsed.title_id, title_id))
            return -1;
        if (strlen(title_id) != 9)
            return -1;
        memcpy(parsed.title_id, title_id, sizeof(parsed.title_id));
    }
    if ((!title_id && !parsed.title[0]) || strlen(parsed.title_id) != 9 || memcmp(parsed.title_id, "CUSA", 4))
        return -1;
    for (size_t i = 4; i < 9; ++i)
        if (parsed.title_id[i] < '0' || parsed.title_id[i] > '9')
            return -1;
    *metadata = parsed;
    return 0;
}

int sfo_parse(crypto_read_at read, void *context, size_t size, SfoMetadata *metadata)
{
    return parse_sfo(read, context, size, NULL, metadata);
}

int sfo_parse_save(crypto_read_at read, void *context, size_t size, const char *title_id,
                   SfoMetadata *metadata)
{
    return parse_sfo(read, context, size, title_id, metadata);
}
