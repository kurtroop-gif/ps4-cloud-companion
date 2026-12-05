#include "http_internal.h"

#include <stdio.h>
#include <string.h>

int companion_exchange(const char *base, const char *path, HttpRequest *request,
                    char *response, size_t capacity)
{
    char url[PLATFORM_URL_SIZE + PROTOCOL_UPLOAD_PATH_SIZE];
    size_t length = strlen(base);
    if (!length || length >= PLATFORM_URL_SIZE || strpbrk(base, "\r\n?#"))
        return -1;
    if (base[length - 1] == '/')
        --length;
    int written = snprintf(url, sizeof(url), "%.*s%s", (int)length, base, path);
    if (written < 0 || (size_t)written >= sizeof(url))
        return -1;
    request->url = url;
    int status;
    return platform_http(request, response, capacity, &status) == 0 ? status : -1;
}
