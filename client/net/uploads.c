#include "http_internal.h"

#include "../core/crypto.h"
#include <string.h>

int companion_upload_source(const char *base_url, const char *token, const char *title_id,
                     const char *game_name, HttpRead read, void *context, size_t size, const int *fd,
                     const SfoMetadata *metadata, UploadResult *result)
{
    char path[PROTOCOL_UPLOAD_PATH_SIZE], response[RESPONSE_SIZE];
    if (!protocol_token_valid(token) || !read || size < 4 || size > PS4CS_MAX_SIZE
        || protocol_upload_path(path, sizeof(path), title_id, game_name)
        || protocol_upload_metadata(path, sizeof(path), metadata))
        return -1;
    HttpRequest request = {.method = HTTP_POST, .bearer = token,
                           .content_type = "application/octet-stream",
                           .read = read, .read_context = context, .body_size = size, .body_fd = fd};
    if (companion_exchange(base_url, path, &request, response, sizeof(response)) != 201
        || protocol_parse_upload(response, result))
        return -1;
    return result->size == size && !strcmp(result->title_id, title_id) ? 0 : -1;
}
