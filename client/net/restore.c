#include "http_internal.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

int companion_restore_pending(const char *base, const char *token, const char *title,
                              uint32_t user, RestoreJob *job)
{
    char path[112], response[256];
    if (title)
        snprintf(path, sizeof(path), "/sync/restore/pending?title_id=%s&ps4_user_id=%u", title, (unsigned)user);
    else
        snprintf(path, sizeof(path), "/sync/restore/pending?ps4_user_id=%u", (unsigned)user);
    HttpRequest request = {.method = HTTP_GET, .bearer = token};
    int status = companion_exchange(base, path, &request, response, sizeof(response));
    if (status == 204)
        return 0;
    if (status != 200 || protocol_parse_restore(response, job))
        return -1;
    if (!job->title_id[0] && title)
        snprintf(job->title_id, sizeof(job->title_id), "%s", title);
    return job->title_id[0] && (!title || !strcmp(job->title_id, title)) ? 1 : -1;
}

int companion_restore_ack(const char *base, const char *token, uint64_t id, int success)
{
    char path[96], response[128];
    snprintf(path, sizeof(path), "/sync/restore/%" PRIu64 "/ack?success=%s", id, success ? "true" : "false");
    HttpRequest request = {.method = HTTP_POST, .bearer = token};
    return companion_exchange(base, path, &request, response, sizeof(response)) == 204 ? 0 : -1;
}

int companion_restore_package(const char *base, const char *token, uint64_t id,
                              HttpWrite write, void *context)
{
    char path[96];
    snprintf(path, sizeof(path), "/sync/restore/%" PRIu64 "/package", id);
    HttpRequest request = {.method = HTTP_GET, .bearer = token, .response_write = write,
                           .response_context = context};
    return companion_exchange(base, path, &request, NULL, 0) == 200 ? 0 : -1;
}


int companion_download_save(const char *base_url, const char *token, uint64_t save_id,
                            const char *title_id, HttpWrite write, void *context)
{
    if (!protocol_token_valid(token) || !save_id || save_id > INT64_MAX || !write
        || strlen(title_id) != 9 || strncmp(title_id, "CUSA", 4)
        || strspn(title_id + 4, "0123456789") != 5)
        return -1;
    char path[80];
    int n = snprintf(path, sizeof(path), "/saves/download/%" PRIu64 "?title_id=%s", save_id, title_id);
    if (n < 0 || (size_t)n >= sizeof(path))
        return -1;
    HttpRequest request = {.method = HTTP_GET, .bearer = token, .response_write = write,
                           .response_context = context};
    return companion_exchange(base_url, path, &request, NULL, 0) == 200 ? 0 : -1;
}
