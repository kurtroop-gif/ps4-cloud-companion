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

_Static_assert(sizeof(OrbisUserServiceUserId) == 4, "SaveData user ID ABI");
_Static_assert(sizeof(OrbisSaveDataDirNameSearchCond) == 64
               && offsetof(OrbisSaveDataDirNameSearchCond, titleId) == 8, "SaveData search input ABI");
_Static_assert(sizeof(OrbisSaveDataDirNameSearchResult) == 56
               && offsetof(OrbisSaveDataDirNameSearchResult, params) == 24, "SaveData search output ABI");

typedef union {
    OrbisSaveDataDirNameSearchResult value;
    uint64_t native_storage[8];
} SearchResult;

static int search_slots(const OrbisSaveDataDirNameSearchCond *search,
                        SearchResult *result,
                        OrbisSaveDataDirName *names, OrbisSaveDataParam *params,
                        OrbisSaveDataSearchInfo *infos, uint32_t limit)
{
    memset(result, 0, sizeof(*result));
    result->value.dirNames = names;
    result->value.dirNamesNum = limit;
    result->value.params = params;
    result->value.infos = infos;
    platform_log_checkpoint("Calling sceSaveDataDirNameSearch");
    int32_t status = sceSaveDataDirNameSearch(search, &result->value);
    ps4_save_log_status("sceSaveDataDirNameSearch", status);
    return status;
}

int platform_savedata_visit_slots(int32_t user, const char *title, SaveSlotVisitor visit, void *context, int report)
{
    int status = ps4_load_save_data();
    if (status)
        return status;
    const size_t limit = ORBIS_SAVE_DATA_DIRNAME_MAX_COUNT;
    OrbisSaveDataDirName *names = calloc(limit, sizeof(*names));
    OrbisSaveDataParam *params = calloc(limit, sizeof(*params));
    OrbisSaveDataSearchInfo *infos = calloc(limit, sizeof(*infos));
    if (!names || !params || !infos) {
        status = -1;
        goto done;
    }
    OrbisSaveDataDirNameSearchCond search;
    memset(&search, 0, sizeof(search));
    search.userId = user;
    OrbisSaveDataTitleId title_id = {0};
    if (title) {
        memcpy(title_id.data, title, 9);
        search.titleId = &title_id;
    }
    SearchResult result;
    status = search_slots(&search, &result, names, params, infos, limit);
    if ((uint32_t)status == PS4_SAVE_DATA_NOT_INITIALIZED)
        platform_log_checkpoint("SaveData not ready; waiting for the game to initialize it");
    if (status < 0)
        goto done;
    if (result.value.setNum > limit || result.value.setNum > result.value.hitNum) {
        platform_log_checkpoint("Invalid SaveData search result count");
        status = -1;
        goto done;
    }
    if (report) {
        char line[240];
        snprintf(line, sizeof(line), "SaveData slots user %08x: hit=%u returned=%u",
                 (unsigned)user, result.value.hitNum, result.value.setNum);
        platform_log_checkpoint(line);
        for (size_t i = 0; i < result.value.setNum; ++i) {
            snprintf(line, sizeof(line),
                     "SaveData slot %.32s: title=%.48s subtitle=%.48s detail=%.64s userParam=0x%08x",
                     names[i].data, params[i].title, params[i].subtitle, params[i].details,
                     params[i].userParam);
            for (char *cursor = line; *cursor; ++cursor)
                if ((unsigned char)*cursor < 32 || *cursor == 127)
                    *cursor = ' ';
            platform_log_checkpoint(line);
        }
    }
    if (!visit)
        goto done;
    status = 0;
    for (size_t i = 0; i < result.value.setNum; ++i) {
        if (!memchr(names[i].data, 0, sizeof(names[i].data)))
            continue;
        status = visit(context, names[i].data, params[i].mtime, infos[i].blocks);
        if (status)
            break;
    }
done:
    free(infos);
    free(params);
    free(names);
    return status;
}
