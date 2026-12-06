#include "prx_release.h"
#include "http_internal.h"

#include <stdio.h>
#include <string.h>

#define PRX_API "/api/v1/client/prx/"

static int exchange(const PrxSource *source, const char *path, HttpRequest *request,
                    char *response, size_t capacity)
{
    const PlatformConfig *config = source->config;
    if (config->legacy_tls || strncmp(config->base_url, "https://", 8)
        || !protocol_token_valid(config->api_token))
        return -1;
    request->bearer = config->api_token;
    return companion_exchange(config->base_url, path, request, response, capacity);
}

int companion_prx_status(PrxSource *source)
{
    char response[192];
    HttpRequest request = {.method = HTTP_GET};
    return exchange(source, "/api/v1/client/status", &request, response, sizeof(response)) == 200
        ? protocol_parse_client_release(response, &source->release) : -1;
}

int companion_prx_download(void *context, HttpWrite write, void *sink)
{
    const PrxSource *source = context;
    char path[128];
    if (!prx_digest_valid(source->release.sha256))
        return -1;
    snprintf(path, sizeof(path), PRX_API "latest?sha256=%s", source->release.sha256);
    HttpRequest request = {.method = HTTP_GET, .response_write = write, .response_context = sink};
    return exchange(source, path, &request, NULL, 0) == 200 ? 0 : -1;
}

int companion_prx_updated(const PrxSource *source)
{
    char path[128], response[128];
    snprintf(path, sizeof(path), PRX_API "updated?sha256=%s", source->release.sha256);
    HttpRequest request = {.method = HTTP_POST};
    return exchange(source, path, &request, response, sizeof(response)) == 204 ? 0 : -1;
}
