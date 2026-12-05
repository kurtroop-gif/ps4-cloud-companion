#include "http_internal.h"

#include <string.h>

int companion_begin(const char *base_url, const char *name, Pairing *pairing)
{
    char body[PROTOCOL_NAME_JSON_SIZE], response[RESPONSE_SIZE];
    if (protocol_init_json(body, sizeof(body), name))
        return -1;
    HttpRequest request = {.method = HTTP_POST, .content_type = "application/json",
                           .body = body, .body_size = strlen(body)};
    if (companion_exchange(base_url, "/auth/init", &request, response, sizeof(response)) != 200)
        return -1;
    return protocol_parse_init(response, pairing);
}

PollStatus companion_poll(const char *base_url, const Pairing *pairing,
                          char token[PROTOCOL_TOKEN_SIZE])
{
    char path[96], response[RESPONSE_SIZE];
    token[0] = '\0';
    if (protocol_poll_path(path, sizeof(path), pairing->device_id))
        return POLL_INVALID;
    HttpRequest request = {.method = HTTP_GET};
    int status = companion_exchange(base_url, path, &request, response, sizeof(response));
    if (status == 404)
        return POLL_EXPIRED;
    return status == 200 ? protocol_parse_poll(response, token) : POLL_INVALID;
}
