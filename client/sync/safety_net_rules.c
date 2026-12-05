#include "safety_net_rules.h"

#include <string.h>

int safety_net_valid_title(const char *title)
{
    return strlen(title) == 9 && !strncmp(title, "CUSA", 4)
        && strspn(title + 4, "0123456789") == 5;
}

int safety_net_skip_entry(const char *name, int keep_system)
{
    return !strcmp(name, ".") || !strcmp(name, "..") || (keep_system && !strcmp(name, "sce_sys"));
}

int safety_net_replace(SafetyNetReplace replace, void *context)
{
    int status = replace(context, 0);
    return status && replace(context, 1) ? -2 : status;
}
