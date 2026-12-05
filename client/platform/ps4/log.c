#define _POSIX_C_SOURCE 200809L

#include "platform_ps4.h"
#include "../platform.h"

#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <orbis/libkernel.h>

static void append_log(const char *message, bool durable)
{
    int fd = sceKernelOpen(COMPANION_DIR "/companion.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0)
        return;

    char line[256];
    size_t used = 0;
    struct timespec now;
    if (!clock_gettime(CLOCK_MONOTONIC, &now)) {
        int prefix = snprintf(line, sizeof(line), "[mono %lld.%03ld] ",
                              (long long)now.tv_sec, now.tv_nsec / 1000000);
        if (prefix > 0 && (size_t)prefix < sizeof(line) - 1)
            used = (size_t)prefix;
    }
    while (used < sizeof(line) - 1 && *message)
        line[used++] = *message++;
    line[used++] = '\n';

    size_t written = 0;
    while (written < used) {
        size_t n = sceKernelWrite(fd, line + written, used - written);
        if (!n || n > used - written)
            break;
        written += n;
    }
    if (durable)
        sceKernelFsync(fd);
    sceKernelClose(fd);
}

void platform_log(const char *message)
{
    append_log(message, false);
}

void platform_log_checkpoint(const char *message)
{
    append_log(message, true);
}

void platform_notify(const char *message)
{
    OrbisNotificationRequest *request = calloc(1, sizeof(*request));
    if (!request) {
        platform_log("Could not allocate system notification");
        return;
    }
    request->type = NotificationRequest;
    request->targetId = -1;
    snprintf(request->message, sizeof(request->message), "%s", message);
    if (sceKernelSendNotificationRequest(0, request, sizeof(*request), 0) < 0)
        platform_log("Could not send system notification");
    free(request);
}
