#define _POSIX_C_SOURCE 200809L

#include "savedata_ps4_internal.h"
#include "platform_ps4.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <orbis/Sysmodule.h>
#include <orbis/UserService.h>
#include <orbis/libkernel.h>

typedef struct {
    OrbisUserServiceLoginUserIdList login;
    union {
        OrbisUserServiceRegisteredUserIdList registered;
        // Reserve native output space beyond the SDK list before parsing documented IDs.
        uint64_t native_storage[64];
    };
} UserLists;

static int load_user_service(void)
{
    static int loaded;
    if (!loaded) {
        platform_log_checkpoint("Loading libSceUserService");
        int status = (int32_t)sceSysmoduleLoadModuleInternal(ORBIS_SYSMODULE_INTERNAL_USER_SERVICE);
        ps4_save_log_status("libSceUserService load", status);
        if (status < 0)
            return status;
        loaded = 1;
    }
    return 0;
}

int ps4_current_user(int32_t *user)
{
    if (load_user_service())
        return -1;
    int32_t status = sceUserServiceGetForegroundUser(user);
    if ((uint32_t)status == ORBIS_USER_SERVICE_ERROR_NOT_INITIALIZED) {
        status = sceUserServiceInitialize(NULL);
        if (status && (uint32_t)status != ORBIS_USER_SERVICE_ERROR_ALREADY_INITIALIZED)
            return status;
        status = sceUserServiceGetForegroundUser(user);
    }
    if (status < 0 || *user < 0)
        status = sceUserServiceGetInitialUser(user);
    return status < 0 || *user < 0 ? (status < 0 ? status : -1) : 0;
}

static int32_t mounted_account_user = -1;
static uint64_t mounted_account;

uint64_t platform_profile_account(int32_t id)
{
    return id == mounted_account_user ? mounted_account : 0;
}

typedef struct {
    ConsoleProfile *profiles;
    size_t count;
    int report;
} ProfileList;

/* The console stores a NUL-padded local username in a 17-byte record. */
static int read_local_username(int32_t id, char *name)
{
    char path[64];
    snprintf(path, sizeof(path), "/user/home/%08x/username.dat", (unsigned)id);
    int fd = sceKernelOpen(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK, 0);
    if (fd < 0)
        return fd;
    char record[17];
    ssize_t size = read(fd, record, sizeof(record));
    close(fd);
    if (size != sizeof(record) || !record[0] || record[16])
        return -1;
    size_t length = strlen(record);
    for (size_t i = 0; i < length; ++i)
        if ((unsigned char)record[i] < 32 || record[i] == 127)
            return -1;
    memcpy(name, record, length + 1);
    return 0;
}

static void add_profile(ProfileList *list, int32_t id, int known, int report)
{
    if (id <= 0 || id == ORBIS_USER_SERVICE_USER_ID_SYSTEM || list->count == CONSOLE_PROFILE_LIMIT)
        return;
    for (size_t i = 0; i < list->count; ++i)
        if (list->profiles[i].id == (uint32_t)id)
            return;
    ConsoleProfile *profile = &list->profiles[list->count];
    if (known && report)
        platform_log_checkpoint("Calling sceUserServiceGetUserName for a known local profile");
    int status = sceUserServiceGetUserName(id, profile->name, sizeof(profile->name));
    if (status || !profile->name[0] || !memchr(profile->name, 0, sizeof(profile->name))) {
        memset(profile, 0, sizeof(*profile));
        if (known && report) {
            char line[112];
            snprintf(line, sizeof(line), "sceUserServiceGetUserName userId=%08x returned 0x%08x",
                     (unsigned)id, (unsigned)(status ? status : -1));
            platform_log(line);
        }
        if (!known)
            return;
        if (report)
            platform_log_checkpoint("Opening username.dat for a known local profile");
        int file_status = read_local_username(id, profile->name);
        if (report) {
            char line[96];
            snprintf(line, sizeof(line), "username.dat userId=%08x read: 0x%08x",
                     (unsigned)id, (unsigned)file_status);
            platform_log(line);
        }
        if (file_status) {
            if ((uint32_t)status != ORBIS_USER_SERVICE_ERROR_NOT_LOGGED_IN)
                return;
            snprintf(profile->name, sizeof(profile->name), "PS4 %08x", (unsigned)id);
        }
    }
    profile->id = (uint32_t)id;
    uint64_t account = platform_profile_account(id);
    if (account)
        snprintf(profile->account_id, sizeof(profile->account_id), "%016llx", (unsigned long long)account);
    ++list->count;
}

static int profile_directory(void *context, const char *name)
{
    if (strlen(name) == 8 && strspn(name, "0123456789abcdefABCDEF") == 8) {
        unsigned long id = strtoul(name, NULL, 16);
        if (id <= INT32_MAX)
            add_profile(context, (int32_t)id, 1, ((ProfileList *)context)->report);
    }
    return 0;
}

static int compare_profiles(const void *first, const void *second)
{
    const ConsoleProfile *a = first, *b = second;
    return (a->id > b->id) - (a->id < b->id);
}

size_t platform_savedata_profiles(ConsoleProfile profiles[CONSOLE_PROFILE_LIMIT])
{
    int32_t user = -1;
    if (load_user_service())
        return 0;
    ps4_current_user(&user);
    static int reported;
    ProfileList list = {.profiles = profiles, .report = !reported};
    UserLists *lists = calloc(1, sizeof(*lists));
    if (!lists)
        return 0;
    int status = sceUserServiceGetLoginUserIdList(&lists->login);
    if (!reported)
        ps4_save_log_status("sceUserServiceGetLoginUserIdList", status);
    if (!status)
        for (size_t i = 0; i < ORBIS_USER_SERVICE_MAX_LOGIN_USERS; ++i)
            add_profile(&list, lists->login.userId[i], 1, !reported);
    if (!reported)
        platform_log_checkpoint("Calling sceUserServiceGetRegisteredUserIdList");
    status = sceUserServiceGetRegisteredUserIdList(&lists->registered);
    if (!reported)
        ps4_save_log_status("sceUserServiceGetRegisteredUserIdList", status);
    if (!status)
        for (size_t i = 0; i < ORBIS_USER_SERVICE_MAX_REGISTER_USERS; ++i)
            add_profile(&list, lists->registered.userId[i], 1, !reported);
    free(lists);
    add_profile(&list, user, 1, !reported);
    if (!reported)
        platform_log_checkpoint("Scanning local profile directories");
    status = platform_save_dirs("/user/home", profile_directory, &list);
    if (status && !reported)
        ps4_save_log_status("Scan /user/home errno", errno);
    reported = 1;
    qsort(profiles, list.count, sizeof(*profiles), compare_profiles);
    return list.count;
}

int ps4_read_profile(int32_t user, ConsoleProfile *profile)
{
    ProfileList list = {.profiles = profile};
    add_profile(&list, user, 0, 0);
    return list.count ? 0 : -1;
}

static int32_t ready_user = -1;
static struct timespec ready_since;

int platform_savedata_ready_for(int32_t user, unsigned seconds)
{
    struct timespec now;
    if (user <= 0 || user != ready_user || clock_gettime(CLOCK_MONOTONIC, &now))
        return 0;
    time_t elapsed = now.tv_sec - ready_since.tv_sec;
    return elapsed > (time_t)seconds
        || (elapsed == (time_t)seconds && now.tv_nsec >= ready_since.tv_nsec);
}

typedef struct {
    int32_t user;
    char title[10];
} AccountProbe;

static int read_mounted_account(void *context, const char *slot, time_t mtime, uint64_t blocks)
{
    (void)mtime;
    (void)blocks;
    const AccountProbe *probe = context;
    Ps4SaveMount mount;
    SfoMetadata *metadata = calloc(1, sizeof(*metadata));
    if (!metadata)
        return -1;
    if (pthread_mutex_lock(&ps4_save_mount_lock)) {
        free(metadata);
        return -1;
    }
    int status = ps4_mount_slot(probe->user, NULL, slot, NULL, 0, &mount);
    if (!status) {
        char path[64];
        snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", mount.path);
        platform_log_checkpoint("Reading Account ID from read-only mounted param.sfo");
        uint64_t account = 0;
        if (!platform_read_save_sfo(path, probe->title, metadata) && metadata->account_id[0])
            account = strtoull(metadata->account_id, NULL, 16);
        if (ps4_unmount_slot(&mount) < 0)
            status = -2;
        else if (account && account != UINT64_MAX) {
            mounted_account_user = probe->user;
            mounted_account = account;
            status = 1;
        }
    } else if (status != -2) {
        status = 0;
    }
    free(metadata);
    pthread_mutex_unlock(&ps4_save_mount_lock);
    return status;
}

int platform_savedata_probe_account(const char *title_id, int32_t *foreground)
{
    int32_t id = -1;
    *foreground = -1;
    if (ps4_current_user(&id) || id <= 0)
        return 0;
    *foreground = id;
    if (platform_profile_account(id))
        return 0;
    static time_t last_attempt;
    static int32_t last_user = -1;
    time_t now = time(NULL);
    if (id == last_user && now >= last_attempt && now - last_attempt < 60)
        return 0;
    last_user = id;
    last_attempt = now;
    AccountProbe probe = {.user = id};
    memcpy(probe.title, title_id, sizeof(probe.title));
    int result = platform_savedata_visit_slots(id, NULL, read_mounted_account, &probe, 1);
    if (result >= 0 && id != ready_user && !clock_gettime(CLOCK_MONOTONIC, &ready_since)) {
        ready_user = id;
        platform_log_checkpoint("SaveData ready for foreground profile; waiting 15 seconds before restore");
    }
    platform_log(result == 1 ? "Foreground Account ID recovered from mounted SFO"
                             : "Foreground Account ID unavailable from mounted saves");
    if ((uint32_t)result == PS4_SAVE_DATA_NOT_INITIALIZED)
        last_user = -1;  // Retry on the next worker tick once the game has initialized SaveData.
    return result == -2 ? -2 : 0;
}
