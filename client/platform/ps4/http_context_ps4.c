#include "platform_ps4.h"
#include "../platform.h"
#include <stdbool.h>

#include <orbis/Http.h>
#include <orbis/Net.h>
#include <orbis/Ssl.h>
#include <orbis/Sysmodule.h>

#include <stdio.h>

enum {
    NET_POOL_SIZE = 16 * 1024,
    SSL_POOL_SIZE = 256 * 1024,
    HTTP_POOL_SIZE = 256 * 1024,
};

static size_t loaded_modules;
static int pool = -1, ssl = -1, http = -1;
static int network_started;

static void trace_result(const char *operation, int status)
{
    char line[96];
    snprintf(line, sizeof(line), "%s returned 0x%08x", operation, (unsigned)status);
    platform_log_checkpoint(line);
}

void platform_ps4_http_shutdown(void)
{
    if (http >= 0) {
        platform_log_checkpoint("HTTP: calling sceHttpTerm");
        sceHttpTerm(http);
        http = -1;
    }
    if (ssl >= 0) {
        sceSslTerm(ssl);
        ssl = -1;
    }
    if (pool >= 0) {
        sceNetPoolDestroy(pool);
        pool = -1;
    }
    // The game can own Net, so do not call sceNetTerm from the plugin.
    network_started = 0;
}

int platform_ps4_http_context(void)
{
    if (http >= 0)
        return http;
    static const enum OrbisSysModuleInternal modules[] = {
        ORBIS_SYSMODULE_INTERNAL_NET, ORBIS_SYSMODULE_INTERNAL_SSL, ORBIS_SYSMODULE_INTERNAL_HTTP
    };
    while (loaded_modules < sizeof(modules) / sizeof(modules[0])) {
        int status = (int32_t)sceSysmoduleLoadModuleInternal(modules[loaded_modules]);
        if (status < 0) {
            trace_result("Loading HTTP module", status);
            return -1;
        }
        ++loaded_modules;
    }
    if (!network_started) {
        platform_log_checkpoint("HTTP: calling sceNetInit");
        int net = sceNetInit();
        trace_result("sceNetInit", net);
        network_started = net >= 0;
    }
    platform_log_checkpoint("HTTP: calling sceNetPoolCreate");
    pool = sceNetPoolCreate("cloud_companion", NET_POOL_SIZE, 0);
    trace_result("sceNetPoolCreate", pool);
    if (pool < 0)
        return -1;
    platform_log_checkpoint("HTTP: calling sceSslInit");
    ssl = sceSslInit(SSL_POOL_SIZE);
    trace_result("sceSslInit", ssl);
    if (ssl >= 0) {
        platform_log_checkpoint("HTTP: calling sceHttpInit");
        http = sceHttpInit(pool, ssl, HTTP_POOL_SIZE);
        trace_result("sceHttpInit", http);
    }
    if (http < 0)
        platform_ps4_http_shutdown();
    return http;
}
