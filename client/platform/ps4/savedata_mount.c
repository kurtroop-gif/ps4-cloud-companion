#define _POSIX_C_SOURCE 200809L

#include "savedata_ps4_internal.h"
#include "platform_ps4.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include <orbis/SaveData.h>
#include <orbis/Sysmodule.h>
#include <orbis/UserService.h>
#include <orbis/libkernel.h>

pthread_mutex_t ps4_save_mount_lock = PTHREAD_MUTEX_INITIALIZER;

_Static_assert(sizeof(OrbisSaveDataMount) == 80 && offsetof(OrbisSaveDataMount, mountMode) == 40,
               "SaveData mount input ABI");
_Static_assert(sizeof(OrbisSaveDataMount2) == 64 && offsetof(OrbisSaveDataMount2, mountMode) == 24,
               "SaveData mount2 input ABI");

/* The SDK describes the mount point at offset zero. Allow the native result's
 * full 64-byte output even with SDK variants declaring a shorter struct. */
typedef union {
    OrbisSaveDataMountResult value;
    uint64_t native_storage[8];
} MountResult;

void ps4_save_log_status(const char *operation, int32_t status)
{
    char line[128];
    snprintf(line, sizeof(line), "%s returned 0x%08x", operation, (unsigned)status);
    platform_log_checkpoint(line);
}

int ps4_load_save_data(void)
{
    static int loaded;
    if (!loaded) {
        platform_log_checkpoint("Loading libSceSaveData");
        int32_t status = (int32_t)sceSysmoduleLoadModuleInternal(ORBIS_SYSMODULE_INTERNAL_SAVE_DATA);
        ps4_save_log_status("libSceSaveData load", status);
        if (status < 0)
            return status;
        loaded = 1;
    }
    return 0;
}

static int call_mount(int32_t user, const OrbisSaveDataDirName *name, const char *title_id,
                      const char *fingerprint, int write, MountResult *result)
{
    memset(result, 0, sizeof(*result));
    int32_t status;
    if (!title_id) {
        OrbisSaveDataMount2 request;
        memset(&request, 0, sizeof(request));
        request.userId = user;
        request.dirName = name;
        request.mountMode = write ? ORBIS_SAVE_DATA_MOUNT_MODE_RDWR : ORBIS_SAVE_DATA_MOUNT_MODE_RDONLY;
        if (write == 2) {
            request.mountMode |= ORBIS_SAVE_DATA_MOUNT_MODE_CREATE2;
            request.blocks = 1024;
        }
        platform_log_checkpoint(write ? "Calling sceSaveDataMount2 RDWR" : "Calling sceSaveDataMount2 read-only");
        status = sceSaveDataMount2(&request, &result->value);
        ps4_save_log_status("sceSaveDataMount2", status);
    } else {
        OrbisSaveDataMount request;
        OrbisSaveDataTitleId title;
        OrbisSaveDataFingerprint digest;
        memset(&request, 0, sizeof(request));
        memset(&title, 0, sizeof(title));
        memset(&digest, 0, sizeof(digest));
        memcpy(title.data, title_id, sizeof(title.data));
        request.titleId = title.data;
        if (fingerprint) {
            memcpy(digest.data, fingerprint, sizeof(digest.data));
            request.fingerprint = digest.data;
        }
        request.userId = user;
        request.dirName = name->data;
        request.mountMode = ORBIS_SAVE_DATA_MOUNT_MODE_RDONLY;
        platform_log_checkpoint("Calling sceSaveDataMount read-only");
        status = sceSaveDataMount(&request, &result->value);
        ps4_save_log_status("sceSaveDataMount", status);
    }
    return status;
}

int ps4_unmount_slot(Ps4SaveMount *mount)
{
    platform_log_checkpoint("Calling sceSaveDataUmount");
    int32_t status = sceSaveDataUmount(&mount->point);
    ps4_save_log_status("sceSaveDataUmount", status);
    return status;
}

int ps4_mount_slot(int32_t user, const char *title_id, const char *slot, const char *fingerprint,
                      int write, Ps4SaveMount *mount)
{
    OrbisSaveDataDirName name;
    memset(&name, 0, sizeof(name));
    size_t length = strlen(slot);
    if (!length || length >= sizeof(name.data) || !strcmp(slot, ".") || !strcmp(slot, "..")
        || strpbrk(slot, "/\\:\r\n"))
        return -1;
    memcpy(name.data, slot, length);
    if (user < 0 && ps4_current_user(&user))
        return -1;
    int32_t status = ps4_load_save_data();
    if (status)
        return status;
    MountResult result;
    status = call_mount(user, &name, title_id, fingerprint, write, &result);
    if (status < 0)
        return status;
    memcpy(mount->point.data, result.value.mountPathName, sizeof(mount->point.data));

    char path[sizeof(result.value.mountPathName) + 1];
    memcpy(path, result.value.mountPathName, sizeof(result.value.mountPathName));
    path[sizeof(result.value.mountPathName)] = '\0';
    const char *name_only = path + (path[0] == '/');
    if (!memchr(path, '\0', sizeof(result.value.mountPathName)) || strncmp(name_only, "savedata", 8)
        || !name_only[8] || strspn(name_only + 8, "0123456789") != strlen(name_only + 8)) {
        return ps4_unmount_slot(mount) < 0 ? -2 : -1;
    }
    snprintf(mount->path, sizeof(mount->path), "/%s", name_only);
    return 0;
}
