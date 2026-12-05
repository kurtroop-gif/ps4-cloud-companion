#include "http_internal.h"

#include <stdio.h>
#include <string.h>

void companion_backup_recovery_key(const PlatformConfig *config)
{
    if (config->legacy_tls || strncmp(config->base_url, "https://", 8)
        || !protocol_token_valid(config->api_token)
        || strspn(config->save_key, "0123456789abcdefABCDEF") != 64)
        return;

    const char *path = "/devices/recovery-key";
    char response[256];
    HttpRequest permission = {.method = HTTP_GET, .bearer = config->api_token};
    int status = companion_exchange(config->base_url, path, &permission, response, sizeof(response));
    if (status != 204)
        return;
    platform_log("Cloud recovery key backup authorized");

    HttpRequest upload = {.method = HTTP_POST, .bearer = config->api_token,
                          .content_type = "text/plain", .body = config->save_key, .body_size = 64};
    status = companion_exchange(config->base_url, path, &upload, response, sizeof(response));
    if (status == 204)
        platform_log("Cloud recovery key backup saved");
    else
        platform_log("Cloud recovery key backup not accepted; will check again");
}

int companion_get_recovery_transfer(const PlatformConfig *config, char *packet, size_t capacity)
{
    if (config->legacy_tls || strncmp(config->base_url, "https://", 8)
        || !protocol_token_valid(config->api_token))
        return -1;
    HttpRequest request = {.method = HTTP_GET, .bearer = config->api_token};
    return companion_exchange(config->base_url, "/devices/recovery-transfer", &request, packet, capacity);
}

int companion_ack_recovery_transfer(const PlatformConfig *config, const char *id)
{
    char path[80], response[128];
    snprintf(path, sizeof(path), "/devices/recovery-transfer/%.32s/ack", id);
    HttpRequest request = {.method = HTTP_POST, .bearer = config->api_token};
    return companion_exchange(config->base_url, path, &request, response, sizeof(response)) == 204 ? 0 : -1;
}
