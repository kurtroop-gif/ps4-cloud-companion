#ifndef COMPANION_PRX_UPDATE_H
#define COMPANION_PRX_UPDATE_H

#include "platform.h"
#include "../core/prx.h"

typedef int (*PrxDownload)(void *source, HttpWrite write, void *context);

int platform_prx_cleanup(const char *path);
int platform_prx_digest(const char *path, char digest[PRX_SHA256_SIZE]);
int platform_prx_update(const char *path, const char *digest, PrxDownload download, void *source);

#endif
