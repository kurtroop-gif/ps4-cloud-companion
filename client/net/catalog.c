#include "http_internal.h"

#include <stdio.h>

int companion_find_cheats(const char *base_url, const AobTarget *target,
                          char *response, size_t capacity)
{
    if (!aob_target_valid(target))
        return -1;
    char path[85];
    int written = snprintf(path, sizeof(path), "/cheats/search?title_id=%s&version=%s&limit=8",
                           target->title_id, target->version);
    if (written < 0 || (size_t)written >= sizeof(path))
        return -1;
    HttpRequest request = {.method = HTTP_GET};
    return companion_exchange(base_url, path, &request, response, capacity) == 200 ? 0 : -1;
}
