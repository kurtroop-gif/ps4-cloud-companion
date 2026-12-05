#include "http_internal.h"

#include <stdlib.h>
#include <string.h>

int companion_register_profiles(const char *base_url, const char *token,
                                const ConsoleProfile *profiles, size_t count)
{
    if (!protocol_token_valid(token))
        return -1;
    char *body = malloc(PROTOCOL_PROFILE_JSON_SIZE);
    if (!body)
        return -1;
    int status = -1;
    if (!protocol_profiles_json(body, PROTOCOL_PROFILE_JSON_SIZE, profiles, count)) {
        HttpRequest request = {.method = HTTP_POST, .bearer = token, .content_type = "application/json",
                               .body = body, .body_size = strlen(body)};
        char response[128];
        status = companion_exchange(base_url, "/devices/profiles", &request, response, sizeof(response));
    }
    free(body);
    return status;
}
