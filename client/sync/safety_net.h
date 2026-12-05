#ifndef COMPANION_SAFETY_NET_H
#define COMPANION_SAFETY_NET_H

/* backup_root must exist and be private to the companion. Incoming is a verified,
 * unpacked save directory. System metadata at the mount root is preserved.
 * Returns -2 if applying the staged files failed and rollback also failed.
 */
int safety_net_restore(const char *mounted, const char *incoming,
                       const char *backup_root, const char *title_id);

/* Only for a private directory created by the caller for this operation. */
int safety_net_remove_staging(const char *path);

#endif
