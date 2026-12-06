#ifndef COMPANION_INSTALLER_PLUGINS_H
#define COMPANION_INSTALLER_PLUGINS_H

#include <stdio.h>

#include "../core/version.h"

#define INSTALLER_PRX COMPANION_PRX_PATH
#define LEGACY_INSTALLER_PRX "/data/cloud_companion/cloud_companion.prx"

int update_plugins(FILE *input, FILE *output);

#endif
