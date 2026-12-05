#define _POSIX_C_SOURCE 200809L

#include "../platform.h"

#include <curl/curl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>

typedef struct {
    char *data;
    size_t used;
    size_t capacity;
    const HttpRequest *request;
} Response;

typedef struct {
    const HttpRequest *request;
    size_t remaining;
} Stream;

static pthread_once_t curl_once = PTHREAD_ONCE_INIT;
static CURLcode curl_initialized;

static void init_curl(void)
{
    curl_initialized = curl_global_init(CURL_GLOBAL_DEFAULT);
}

static size_t receive(char *data, size_t size, size_t count, void *context)
{
    Response *response = context;
    size_t bytes = size * count;
    if (response->request->response_write)
        return response->request->response_write(response->request->response_context,
                                                 (const uint8_t *)data, bytes) ? 0 : bytes;
    if (bytes >= response->capacity - response->used || memchr(data, '\0', bytes))
        return 0;
    memcpy(response->data + response->used, data, bytes);
    response->used += bytes;
    response->data[response->used] = '\0';
    return bytes;
}

static size_t send_chunk(char *buffer, size_t size, size_t count, void *context)
{
    Stream *stream = context;
    size_t capacity = size * count;
    if (capacity > stream->remaining)
        capacity = stream->remaining;
    if (capacity > 64u * 1024u)
        capacity = 64u * 1024u;
    if (!capacity)
        return 0;
    size_t sent = stream->request->read(stream->request->read_context,
                                        (uint8_t *)buffer, capacity);
    if (!sent || sent > capacity)
        return CURL_READFUNC_ABORT;
    stream->remaining -= sent;
    return sent;
}

static int append_header(struct curl_slist **headers, const char *name, const char *value)
{
    char line[160];
    int length = snprintf(line, sizeof(line), "%s: %s", name, value);
    if (length < 0 || (size_t)length >= sizeof(line) || strpbrk(value, "\r\n"))
        return -1;
    struct curl_slist *updated = curl_slist_append(*headers, line);
    if (!updated)
        return -1;
    *headers = updated;
    return 0;
}

int platform_http(const HttpRequest *request, char *response, size_t capacity, int *status)
{
    if ((!capacity && !request->response_write) || pthread_once(&curl_once, init_curl) || curl_initialized != CURLE_OK)
        return -1;
    CURL *curl = curl_easy_init();
    if (!curl)
        return -1;
    struct curl_slist *headers = NULL;
    Response sink = {response, 0, capacity, request};
    Stream stream = {request, request->body_size};
    int result = -1;
    long code;
    if (capacity)
        response[0] = '\0';
    *status = 0;
    if (request->content_type && append_header(&headers, "Content-Type", request->content_type))
        goto done;
    if (request->bearer) {
        char value[64];
        int n = snprintf(value, sizeof(value), "Bearer %s", request->bearer);
        if (n < 0 || (size_t)n >= sizeof(value) || append_header(&headers, "Authorization", value))
            goto done;
    }

#define SET(option, value) do { if (curl_easy_setopt(curl, option, value) != CURLE_OK) goto done; } while (0)
#if LIBCURL_VERSION_NUM >= 0x075500
    SET(CURLOPT_PROTOCOLS_STR, "http,https");
#else
    SET(CURLOPT_PROTOCOLS, (long)(CURLPROTO_HTTP | CURLPROTO_HTTPS));
#endif
    SET(CURLOPT_URL, request->url);
    SET(CURLOPT_HTTPHEADER, headers);
    SET(CURLOPT_NOSIGNAL, 1L);
    SET(CURLOPT_CONNECTTIMEOUT, 5L);
    SET(CURLOPT_TIMEOUT, 30L);
    SET(CURLOPT_WRITEFUNCTION, receive);
    SET(CURLOPT_WRITEDATA, &sink);
    if (request->method == HTTP_POST) {
        SET(CURLOPT_POST, 1L);
        SET(CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)request->body_size);
        if (request->read) {
            SET(CURLOPT_READFUNCTION, send_chunk);
            SET(CURLOPT_READDATA, &stream);
        } else {
            SET(CURLOPT_POSTFIELDS, request->body ? request->body : "");
        }
    }
#undef SET
    if (curl_easy_perform(curl) == CURLE_OK
        && curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code) == CURLE_OK) {
        *status = (int)code;
        result = 0;
    }

done:
    curl_easy_cleanup(curl);
    curl_slist_free_all(headers);
    return result;
}
