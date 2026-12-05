#ifndef COMPANION_SAFETY_NET_RULES_H
#define COMPANION_SAFETY_NET_RULES_H

enum { SAFETY_NET_TREE_DEPTH = 16 };

int safety_net_valid_title(const char *title);
int safety_net_skip_entry(const char *name, int keep_system);

typedef int (*SafetyNetReplace)(void *context, int rollback);
/* Returns -2 when replacement and rollback both fail. */
int safety_net_replace(SafetyNetReplace replace, void *context);

#endif
