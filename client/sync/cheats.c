#define _POSIX_C_SOURCE 200809L

#include "cheats.h"

#include <stdlib.h>

#include "../platform/platform.h"
#include "../net/companion.h"

typedef struct {
    const uint8_t *text;
    AobReadAt read;
    void *context;
    size_t size;
    const AobTarget *target;
    const char *response;
    size_t *ported;
} CheatExport;

static int write_cheats(void *context, FILE *output)
{
    const CheatExport *export = context;
    int result = export->read
        ? aob_port_response_reader(export->read, export->context, export->size, export->target,
                                   export->response, output, export->ported)
        : aob_port_response(export->text, export->size, export->target, export->response, output,
                            export->ported);
    return result ? -1 : !*export->ported;
}

static int port_cheats(const uint8_t *text, AobReadAt read, void *context, size_t size,
                        const AobTarget *target,
                         const char *response, const char *path, size_t *ported)
{
    *ported = 0;
    if (!aob_target_valid(target))
        return -1;
    char default_path[PLATFORM_PATH_SIZE];
    if (!path) {
        int n = snprintf(default_path, sizeof(default_path), "/data/GoldHEN/cheats/json/%s_%s.json",
                         target->title_id, target->version);
        if (n < 0 || (size_t)n >= sizeof(default_path))
            return -1;
        path = default_path;
    }
    CheatExport export = {.text = text, .read = read, .context = context, .size = size,
                          .target = target, .response = response, .ported = ported};
    int result = platform_publish_text(path, ".tmp.XXXXXX", 0, write_cheats, &export);
    if (result)
        *ported = 0;
    return result;
}

int platform_port_cheats(const uint8_t *text, size_t size, const AobTarget *target,
                         const char *response, const char *path, size_t *ported)
{
    return port_cheats(text, NULL, NULL, size, target, response, path, ported);
}

static int fetch_and_port(const char *base_url, const uint8_t *text, AobReadAt read, void *context,
                          size_t size,
                                   const AobTarget *target, const char *path, size_t *ported)
{
    *ported = 0;
    size_t capacity = 1024 * 1024;
    char *response = malloc(capacity);
    if (!response)
        return -1;
    int result = companion_find_cheats(base_url, target, response, capacity);
    if (!result)
        result = port_cheats(text, read, context, size, target, response, path, ported);
    free(response);
    return result;
}

int platform_fetch_and_port_cheats(const char *base_url, const uint8_t *text, size_t size,
                                   const AobTarget *target, const char *path, size_t *ported)
{
    return fetch_and_port(base_url, text, NULL, NULL, size, target, path, ported);
}

int platform_fetch_and_port_cheats_reader(const char *base_url, AobReadAt read, void *context,
                                          size_t size, const AobTarget *target,
                                          const char *path, size_t *ported)
{
    return fetch_and_port(base_url, NULL, read, context, size, target, path, ported);
}
