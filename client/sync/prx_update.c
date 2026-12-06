#include "prx_update.h"
#include "../core/version.h"
#include "../net/prx_release.h"

#include <string.h>

int sync_prx_update(const PlatformConfig *config)
{
    if (config->legacy_tls || strncmp(config->base_url, "https://", 8))
        return 1;
    PrxSource source = {.config = config};
    if (companion_prx_status(&source))
        return 0;

    int result = platform_prx_update(COMPANION_PRX_PATH, source.release.sha256,
                                     companion_prx_download, &source);
    if (result < 0)
        platform_log("PRX update failed");
    if (result > 0) {
        platform_log("PRX updated and verified; will load on the next game launch");
        if (companion_prx_updated(&source))
            platform_log("PRX update acknowledgement failed");
    }
    return 1;
}
