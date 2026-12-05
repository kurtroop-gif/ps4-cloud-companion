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
    return status < 0 || *user < 0 ? (status < 0 ? status : -1) : 0;
}

typedef struct {
    int32_t user;
    uint64_t account;
} VerifiedAccount;

static VerifiedAccount verified_accounts[CONSOLE_PROFILE_LIMIT];

uint64_t platform_profile_account(int32_t id)
{
    if (id > 0)
        for (size_t i = 0; i < CONSOLE_PROFILE_LIMIT; ++i)
            if (verified_accounts[i].user == id)
                return verified_accounts[i].account;
    return 0;
}

void ps4_note_profile_account(int32_t user, const char *text)
{
    if (user <= 0 || strlen(text) != 16 || strspn(text, "0123456789abcdefABCDEF") != 16)
        return;
    uint64_t account = strtoull(text, NULL, 16);
    if (!account || account == UINT64_MAX)
        return;
    for (size_t i = 0; i < CONSOLE_PROFILE_LIMIT; ++i) {
        if (!verified_accounts[i].user || verified_accounts[i].user == user) {
            verified_accounts[i] = (VerifiedAccount){.user = user, .account = account};
            return;
        }
    }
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

int platform_savedata_foreground_user(int32_t *foreground)
{
    *foreground = -1;
    return ps4_current_user(foreground) || *foreground <= 0 ? -1 : 0;
}
