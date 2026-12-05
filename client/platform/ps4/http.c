#define _POSIX_C_SOURCE 200809L

#include "../platform.h"
#include "../../core/crypto.h"
#include "../../core/protocol.h"
#include "platform_ps4.h"

#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#define sceHttpSetRecvTimeOut openorbis_recv_timeout_stub
#define sceHttpSetAutoRedirect openorbis_redirect_stub
#include <orbis/Http.h>
#undef sceHttpSetRecvTimeOut
#undef sceHttpSetAutoRedirect

int32_t sceHttpSetRecvTimeOut(int32_t id, uint32_t usec);
int32_t sceHttpSetAutoRedirect(int32_t id, int32_t enabled);

enum {
    HTTP_TIMEOUT_US = 5000000,
    HTTPS_SERVER_VERIFY = 0x01,
    HTTPS_CN_CHECK = 0x04,
    HTTPS_KNOWN_CA = 0x20,
};

static bool legacy_tls;


void platform_set_legacy_tls(int enabled)
{
    legacy_tls = enabled != 0;
}


/* sceHttpSendRequest takes one contiguous body. Use an unlinked file mapping. */
static int spool_reader(const HttpRequest *request)
{
    int fd = platform_temp_fd();
    if (fd < 0)
        return -1;
    FILE *file = fdopen(fd, "wb");
    if (!file) {
        close(fd);
        return -1;
    }
    uint8_t *chunk = malloc(PS4CS_CHUNK_SIZE);
    size_t remaining = request->body_size;
    while (chunk && remaining) {
        size_t limit = remaining < PS4CS_CHUNK_SIZE ? remaining : PS4CS_CHUNK_SIZE;
        size_t size = request->read(request->read_context, chunk, limit);
        if (!size || size > limit || fwrite(chunk, 1, size, file) != size)
            break;
        remaining -= size;
    }
    free(chunk);
    int output = -1;
    if (!remaining && !fflush(file))
        output = dup(fd);
    if (fclose(file) && output >= 0) {
        close(output);
        output = -1;
    }
    return output;
}


int platform_http(const HttpRequest *request, char *response, size_t capacity, int *status)
{
    bool https = !strncmp(request->url, "https://", 8);
    if ((!capacity && !request->response_write) || (!https && strncmp(request->url, "http://", 7))
        || (request->read ? (!request->body_size || request->body_size > PS4CS_MAX_SIZE)
                          : request->body_size > PROTOCOL_PROFILE_JSON_SIZE)) {
        platform_log("HTTP failed: invalid request");
        return -1;
    }

    const char *method_name = request->method == HTTP_POST ? "POST" : "GET";
    char message[128];
    snprintf(message, sizeof(message), "%s %s request started", https ? "HTTPS" : "HTTP", method_name);
    platform_log(message);

    int http = platform_ps4_http_context();
    if (http < 0)
        return -1;
    int template = -1, connection = -1, id = -1;
    int result = -1, spool = -1;
    void *mapping = MAP_FAILED;
    uint8_t *download = NULL;
    const char *stage = "creating HTTP template";
    platform_log_checkpoint("HTTP: calling sceHttpCreateTemplate");
    template = sceHttpCreateTemplate(http, "PS4 Cloud Companion", ORBIS_HTTP_VERSION_1_1, 0);
    if (template < 0)
        goto done;
    stage = "disabling automatic redirects";
    platform_log_checkpoint("HTTP: calling sceHttpSetAutoRedirect");
    if (sceHttpSetAutoRedirect(template, 0) < 0)
        goto done;
    stage = "configuring HTTP timeouts";
    platform_log_checkpoint("HTTP: setting resolve, connect, send and receive timeouts");
    if (sceHttpSetResolveTimeOut(template, HTTP_TIMEOUT_US) < 0
        || sceHttpSetConnectTimeOut(template, HTTP_TIMEOUT_US) < 0
        || sceHttpSetSendTimeOut(template, HTTP_TIMEOUT_US) < 0
        || sceHttpSetRecvTimeOut(template, HTTP_TIMEOUT_US) < 0)
        goto done;

    stage = "configuring TLS verification";
    const unsigned verification = HTTPS_SERVER_VERIFY | HTTPS_CN_CHECK | HTTPS_KNOWN_CA;
    if (https && (legacy_tls ? sceHttpsDisableOption(template, verification)
                            : sceHttpsEnableOption(template, verification)) < 0)
        goto done;

    stage = "creating connection";
    connection = sceHttpCreateConnectionWithURL(template, request->url, false);
    if (connection < 0)
        goto done;
    stage = "creating request";
    int method = request->method == HTTP_POST ? ORBIS_METHOD_POST : ORBIS_METHOD_GET;
    id = sceHttpCreateRequestWithURL(connection, method, request->url, request->body_size);
    if (id < 0)
        goto done;
    stage = "setting request headers";
    if (request->content_type && sceHttpAddRequestHeader(id, "Content-Type", request->content_type, 0) < 0)
        goto done;
    if (request->bearer) {
        char authorization[64];
        int n = snprintf(authorization, sizeof(authorization), "Bearer %s", request->bearer);
        if (n < 0 || (size_t)n >= sizeof(authorization) || strpbrk(request->bearer, "\r\n")
            || sceHttpAddRequestHeader(id, "Authorization", authorization, 0) < 0)
            goto done;
    }
    stage = "preparing request body";
    const void *body = request->body;
    if (request->read) {
        int fd = request->body_fd ? *request->body_fd : (spool = spool_reader(request));
        struct stat info;
        if (fd < 0 || platform_fstat(fd, &info) || !S_ISREG(info.st_mode)) {
            platform_log("HTTP: could not inspect upload spool");
            goto done;
        }
        if (info.st_size != (off_t)request->body_size) {
            platform_log("HTTP: upload spool size differs from encrypted container");
            goto done;
        }
        mapping = mmap(NULL, request->body_size, PROT_READ, MAP_PRIVATE, fd, 0);
        if (mapping == MAP_FAILED)
            goto done;
        body = mapping;
    }
    int32_t code;
    stage = "sending request";
    int32_t error = sceHttpSendRequest(id, body, request->body_size);
    if (error >= 0) {
        stage = "reading HTTP status";
        error = sceHttpGetStatusCode(id, &code);
    }
    if (error < 0) {
        int32_t socket_error = 0;
        if (sceHttpGetLastErrno(id, &socket_error) >= 0)
            snprintf(message, sizeof(message), "HTTP %s SDK error 0x%08x, socket errno %d",
                     method_name, (unsigned)error, socket_error);
        else
            snprintf(message, sizeof(message), "HTTP %s SDK error 0x%08x", method_name, (unsigned)error);
        platform_log(message);
        goto done;
    }

    snprintf(message, sizeof(message), "HTTP %s status %d", method_name, code);
    platform_log(message);
    stage = "reading response body";

    *status = code;
    if (code == 204) {
        if (response && capacity)
            response[0] = '\0';
        result = 0;
        goto done;
    }
    if (request->response_write) {
        if (code != 200) {
            result = 0;
            goto done;
        }
        download = malloc(PS4CS_CHUNK_SIZE);
        struct timespec start, current;
        if (!download || clock_gettime(CLOCK_MONOTONIC, &start))
            goto done;
        for (;;) {
            if (clock_gettime(CLOCK_MONOTONIC, &current) || current.tv_sec - start.tv_sec >= 120)
                goto done;
            int count = sceHttpReadData(id, download, PS4CS_CHUNK_SIZE);
            if (count < 0 || count > (int)PS4CS_CHUNK_SIZE)
                goto done;
            if (!count) {
                result = 0;
                goto done;
            }
            if (request->response_write(request->response_context, download, (size_t)count))
                goto done;
        }
    }
    size_t used = 0;
    struct timespec started, now;
    if (clock_gettime(CLOCK_MONOTONIC, &started) < 0)
        goto done;
    for (;;) {
        if (clock_gettime(CLOCK_MONOTONIC, &now) < 0 || now.tv_sec - started.tv_sec >= 10)
            goto done;
        if (used == capacity - 1) {
            char extra;
            if (sceHttpReadData(id, &extra, 1) != 0)
                goto done;
            break;
        }
        size_t remaining = capacity - 1 - used;
        uint32_t limit = remaining > PS4CS_CHUNK_SIZE ? PS4CS_CHUNK_SIZE : (uint32_t)remaining;
        int received = sceHttpReadData(id, response + used, limit);
        if (received < 0 || (uint32_t)received > limit
            || memchr(response + used, '\0', (size_t)received))
            goto done;
        if (!received)
            break;
        used += (size_t)received;
    }
    response[used] = '\0';
    *status = code;
    result = 0;

done:
    if (result) {
        snprintf(message, sizeof(message), "HTTP %s failed: %s", method_name, stage);
        platform_log(message);
    }
    free(download);
    if (id >= 0)
        sceHttpDeleteRequest(id);
    if (mapping != MAP_FAILED)
        munmap(mapping, request->body_size);
    if (spool >= 0)
        close(spool);
    if (connection >= 0)
        sceHttpDeleteConnection(connection);
    if (template >= 0)
        sceHttpDeleteTemplate(template);
    return result;
}
