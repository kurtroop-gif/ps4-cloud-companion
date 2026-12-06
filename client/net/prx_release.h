#ifndef COMPANION_PRX_RELEASE_H
#define COMPANION_PRX_RELEASE_H

#include "../platform/prx_update.h"

typedef struct {
    const PlatformConfig *config;
    ClientRelease release;
} PrxSource;

int companion_prx_status(PrxSource *source);
int companion_prx_download(void *context, HttpWrite write, void *sink);
int companion_prx_updated(const PrxSource *source);

#endif
