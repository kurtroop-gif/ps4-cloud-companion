#include "config.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int set_value(char *out, size_t capacity, const char *value)
{
    size_t len = strlen(value);
    if (len >= capacity)
        return -1;
    memcpy(out, value, len + 1);
    return 0;
}

int config_parse(ConfigReadLine read_line, void *context, PlatformConfig *config)
{
    PlatformConfig parsed = {0};
    char line[PLATFORM_PATH_SIZE + 32];
    int result = 0;
    int next = 0;
    while ((next = read_line(context, line, sizeof(line))) > 0) {
        size_t end = strcspn(line, "\r\n");
        if (end == sizeof(line) - 1) {
            result = -1;
            break;
        }
        line[end] = '\0';
        char *value = strchr(line, '=');
        if (!value || line[0] == '#' || line[0] == ';')
            continue;
        *value++ = '\0';
        if (!strcmp(line, "base_url") || !strcmp(line, "server_url"))
            result = set_value(parsed.base_url, sizeof(parsed.base_url), value);
        else if (!strcmp(line, "api_token"))
            result = set_value(parsed.api_token, sizeof(parsed.api_token), value);
        else if (!strcmp(line, "saves_root"))
            result = set_value(parsed.saves_root, sizeof(parsed.saves_root), value);
        else if (!strcmp(line, "backup_dir"))
            result = set_value(parsed.backup_dir, sizeof(parsed.backup_dir), value);
        else if (!strcmp(line, "save_key"))
            result = set_value(parsed.save_key, sizeof(parsed.save_key), value);
        else if (!strcmp(line, "native_slot"))
            result = set_value(parsed.native_slot, sizeof(parsed.native_slot), value);
        else if (!strcmp(line, "restore_save_id"))
            result = set_value(parsed.restore_save_id, sizeof(parsed.restore_save_id), value);
        else if (!strcmp(line, "text_dump"))
            result = set_value(parsed.text_dump, sizeof(parsed.text_dump), value);
        else if (!strcmp(line, "text_version"))
            result = set_value(parsed.text_version, sizeof(parsed.text_version), value);
        else if (!strcmp(line, "text_base"))
            result = set_value(parsed.text_base, sizeof(parsed.text_base), value);
        else if (!strcmp(line, "poll_interval")) {
            unsigned long seconds = strtoul(value, NULL, 10);
            if (strspn(value, "0123456789") != strlen(value) || seconds < 1 || seconds > 60)
                result = -1;
            else
                parsed.poll_interval = (unsigned)seconds;
        } else if (!strcmp(line, "legacy_tls")) {
            if (strcmp(value, "0") && strcmp(value, "1"))
                result = -1;
            else
                parsed.legacy_tls = value[0] == '1';
        }
        if (result)
            break;
    }
    if (next < 0)
        result = -1;
    if (result == 0)
        *config = parsed;
    return result;
}

static int single_line(const char *value, size_t capacity)
{
    return memchr(value, '\0', capacity) && !strpbrk(value, "\r\n");
}

int config_format(char *data, size_t capacity, const PlatformConfig *config)
{
    if (!single_line(config->base_url, sizeof(config->base_url))
        || !single_line(config->api_token, sizeof(config->api_token))
        || !single_line(config->saves_root, sizeof(config->saves_root))
        || !single_line(config->backup_dir, sizeof(config->backup_dir))
        || !single_line(config->save_key, sizeof(config->save_key))
        || !single_line(config->native_slot, sizeof(config->native_slot))
        || !single_line(config->restore_save_id, sizeof(config->restore_save_id))
        || !single_line(config->text_dump, sizeof(config->text_dump))
        || !single_line(config->text_version, sizeof(config->text_version))
        || !single_line(config->text_base, sizeof(config->text_base)))
        return -1;
    int length = snprintf(data, capacity, "base_url=%s\napi_token=%s\nsaves_root=%s\n"
                         "backup_dir=%s\nsave_key=%s\nlegacy_tls=%d\nnative_slot=%s\nrestore_save_id=%s\n"
                         "text_dump=%s\ntext_version=%s\ntext_base=%s\n",
                         config->base_url, config->api_token, config->saves_root,
                         config->backup_dir, config->save_key, !!config->legacy_tls, config->native_slot,
                         config->restore_save_id, config->text_dump, config->text_version, config->text_base);
    if (length < 0 || (size_t)length >= capacity)
        return -1;
    if (config->poll_interval) {
        int extra = snprintf(data + length, capacity - (size_t)length, "poll_interval=%u\n",
                             config->poll_interval);
        if (extra < 0 || (size_t)extra >= capacity - (size_t)length)
            return -1;
    }
    return 0;
}
