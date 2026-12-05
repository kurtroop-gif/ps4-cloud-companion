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

static const char app_sfo[] = "/app0/sce_sys/param.sfo";

static int valid_title_id(const char title_id[10])
{
    return title_id[9] == '\0' && !memcmp(title_id, "CUSA", 4)
        && strspn(title_id + 4, "0123456789") == 5;
}

int platform_savedata_current_title(char title_id[10])
{
    static int reported;
    OrbisAppInfo info;
    memset(&info, 0, sizeof(info));
    _Static_assert(sizeof(info) == 72 && offsetof(OrbisAppInfo, TitleId) == 16,
                   "sceKernelGetAppInfo ABI");
    int32_t status = sceKernelGetAppInfo(getpid(), &info);
    if (status >= 0 && valid_title_id(info.TitleId)) {
        memcpy(title_id, info.TitleId, sizeof(info.TitleId));
        if (!reported)
            platform_log("Current game Title ID resolved through sceKernelGetAppInfo");
        reported = 1;
        return 0;
    }

    SfoMetadata *metadata = calloc(1, sizeof(*metadata));
    if (metadata && !platform_read_sfo(app_sfo, metadata)) {
        memcpy(title_id, metadata->title_id, sizeof(metadata->title_id));
        free(metadata);
        if (!reported)
            platform_log("Current game Title ID resolved from app param.sfo");
        reported = 1;
        return 0;
    }
    free(metadata);
    if (!reported) {
        char line[136];
        snprintf(line, sizeof(line), "Current game Title ID unavailable: sceKernelGetAppInfo 0x%08x, app SFO unreadable",
                 (unsigned)status);
        platform_log_checkpoint(line);
        reported = 1;
    }
    return -1;
}

static int read_title_metadata(const char title_id[10], SfoMetadata *metadata)
{
    if (!platform_read_sfo(app_sfo, metadata) && !strcmp(metadata->title_id, title_id))
        return 0;
    char path[64];
    snprintf(path, sizeof(path), "/user/appmeta/%s/param.sfo", title_id);
    return platform_read_sfo(path, metadata) || strcmp(metadata->title_id, title_id) ? -1 : 0;
}

void ps4_fill_save_metadata(const Ps4SaveMount *mount, const char *title_id, const char *slot,
                               SfoMetadata *metadata)
{
    char path[PLATFORM_PATH_SIZE];
    snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", mount->path);
    memset(metadata, 0, sizeof(*metadata));
    platform_read_save_sfo(path, title_id, metadata);
    memcpy(metadata->title_id, title_id, sizeof(metadata->title_id));
    snprintf(metadata->dir_name, sizeof(metadata->dir_name), "%s", slot);

    OrbisSaveDataParam *params = calloc(1, sizeof(*params));
    size_t size = 0;
    if (params) {
        platform_log_checkpoint("Calling sceSaveDataGetParam");
        int32_t status = mount->api.get_param(&mount->point, ORBIS_SAVE_DATA_PARAM_TYPE_ALL,
                                             params, sizeof(*params), &size);
        ps4_save_log_status("sceSaveDataGetParam", status);
        if (status >= 0 && size <= sizeof(*params)) {
            if (!metadata->main_title[0] && memchr(params->title, 0, sizeof(params->title)))
                memcpy(metadata->main_title, params->title, sizeof(params->title));
            if (!metadata->subtitle[0] && memchr(params->subtitle, 0, sizeof(params->subtitle)))
                memcpy(metadata->subtitle, params->subtitle, sizeof(params->subtitle));
        }
        free(params);
    }
    // DETAIL stays inside sce_sys/param.sfo in the encrypted save.
    SfoMetadata *app = calloc(1, sizeof(*app));
    if (app && !read_title_metadata(title_id, app)) {
        if (!metadata->subtitle[0] && metadata->main_title[0]
            && strcmp(metadata->main_title, app->title))
            memcpy(metadata->subtitle, metadata->main_title, sizeof(metadata->subtitle));
        memcpy(metadata->title, app->title, sizeof(metadata->title));
        if (strlen(app->title) < sizeof(metadata->main_title)) {
            strcpy(metadata->main_title, app->title);
        } else {
            metadata->main_title[0] = '\0';
        }
    } else {
        // game_name remains the compatibility field. It must not carry a save label.
        memcpy(metadata->title, title_id, sizeof(metadata->title_id));
    }
    free(app);
}

int ps4_set_save_metadata(const Ps4SaveMount *mount, const SfoMetadata *incoming)
{
    int status = 0;
    OrbisSaveDataParam *params = calloc(1, sizeof(*params));
    size_t size = 0;
    if (params) {
        platform_log_checkpoint("Restore: calling sceSaveDataGetParam");
        int rc = mount->api.get_param(&mount->point, ORBIS_SAVE_DATA_PARAM_TYPE_ALL,
                                     params, sizeof(*params), &size);
        if (!rc && size <= sizeof(*params)) {
            memcpy(params->title, incoming->main_title, sizeof(params->title));
            memcpy(params->subtitle, incoming->subtitle, sizeof(params->subtitle));
            memcpy(params->details, incoming->detail, sizeof(params->details));
            params->title[sizeof(params->title) - 1] = 0;
            params->subtitle[sizeof(params->subtitle) - 1] = 0;
            params->details[sizeof(params->details) - 1] = 0;
            if (incoming->has_user_param)
                params->userParam = incoming->user_param;
            platform_log_checkpoint("Restore: calling sceSaveDataSetParam");
            rc = mount->api.set_param(&mount->point, ORBIS_SAVE_DATA_PARAM_TYPE_ALL,
                                     params, sizeof(*params));
        }
        ps4_save_log_status("Restore save display parameters", rc);
        if (rc != 0 || size > sizeof(*params))
            status = -1;
        free(params);
    } else {
        status = -1;
    }
    return status;
}
