#include "savedata_ps4_internal.h"

#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
#include <orbis/libkernel.h>
#include <orbis/Sysmodule.h>

enum { MODULE_LIMIT = 512 };

static int is_savedata_module(const char *path)
{
    const char *slash = strrchr(path, '/');
    const char *name = slash ? slash + 1 : path;
    return !strcasecmp(name, "libSceSaveData") || !strcasecmp(name, "libSceSaveData.sprx")
        || !strcasecmp(name, "libSceSaveData.prx") || !strcasecmp(name, "libSceSaveData.so");
}

static int resolve_symbols(OrbisKernelModule module, Ps4SaveDataApi *api)
{
    static const struct {
        const char *name;
        size_t offset;
    } symbols[] = {
        {"sceSaveDataMount", offsetof(Ps4SaveDataApi, mount)},
        {"sceSaveDataMount2", offsetof(Ps4SaveDataApi, mount2)},
        {"sceSaveDataUmount", offsetof(Ps4SaveDataApi, unmount)},
        {"sceSaveDataGetParam", offsetof(Ps4SaveDataApi, get_param)},
        {"sceSaveDataSetParam", offsetof(Ps4SaveDataApi, set_param)},
        {"sceSaveDataSaveIcon", offsetof(Ps4SaveDataApi, save_icon)},
    };
    _Static_assert(sizeof(void *) == sizeof(api->mount2), "PS4 function pointer ABI");
    for (size_t i = 0; i < sizeof(symbols) / sizeof(*symbols); ++i) {
        void *address = NULL;
        int32_t status = sceKernelDlsym((int32_t)module, symbols[i].name, &address);
        if (status || !address) {
            ps4_save_log_status(symbols[i].name, status ? status : -1);
            return -1;
        }
        memcpy((char *)api + symbols[i].offset, &address, sizeof(address));
        char line[120];
        snprintf(line, sizeof(line), "SaveData: module_handle=0x%08x %s=%p",
                 (unsigned)module, symbols[i].name, address);
        platform_log_checkpoint(line);
    }
    return 0;
}

static int find_savedata_module(OrbisKernelModule *module)
{
    OrbisKernelModule modules[MODULE_LIMIT];
    size_t count = 0;
    int32_t status = sceKernelGetModuleList(modules, MODULE_LIMIT, &count);
    if (status || count > MODULE_LIMIT) {
        ps4_save_log_status("SaveData enumerate loaded modules", status ? status : -1);
        return 0;
    }

    size_t inspected = 0;
    for (size_t i = 0; i < count; ++i) {
        OrbisKernelModuleInfo info = {.size = sizeof(info)};
        if (sceKernelGetModuleInfo(modules[i], &info) || !memchr(info.name, 0, sizeof(info.name)))
            continue;
        ++inspected;
        if (is_savedata_module(info.name)) {
            *module = modules[i];
            return 1;
        }
    }
    char line[116];
    snprintf(line, sizeof(line), "SaveData: no matching module name (%zu/%zu module records read)", inspected, count);
    platform_log_checkpoint(line);
    return 0;
}

static int find_or_load_savedata(OrbisKernelModule *module)
{
    if (find_savedata_module(module)) {
        platform_log_checkpoint("SaveData: using module already loaded by the game");
        return 1;
    }

    // Sysmodule resolves system libraries in the current sandbox. Its result is a
    // status, not a kernel module handle, so check the module list again.
    static int sysmodule_loaded;
    if (!sysmodule_loaded) {
        int32_t status = (int32_t)sceSysmoduleLoadModuleInternal(ORBIS_SYSMODULE_INTERNAL_SAVE_DATA);
        ps4_save_log_status("SaveData sceSysmoduleLoadModuleInternal", status);
        sysmodule_loaded = status == 0;
        if (find_savedata_module(module))
            return 1;
    }

    // Some firmware does not expose system-module records through GetModuleList.
    // Let the sandbox loader resolve the filename and return the actual handle.
    static int32_t fallback_handle = -1;
    if (fallback_handle < 0) {
        fallback_handle = (int32_t)sceKernelLoadStartModule("libSceSaveData.sprx", 0, NULL, 0, NULL, NULL);
        ps4_save_log_status("SaveData sceKernelLoadStartModule by name", fallback_handle);
    }
    if (fallback_handle < 0)
        return 0;
    *module = (OrbisKernelModule)fallback_handle;
    return 1;
}

int32_t ps4_resolve_save_data(Ps4SaveDataApi *api)
{
    if (!platform_restore_startup_ready())
        return (int32_t)PS4_SAVE_DATA_NOT_INITIALIZED;

    // Mount callers hold ps4_save_mount_lock. Keep the resolved table for this game process.
    static Ps4SaveDataApi resolved;
    if (!resolved.mount2) {
        OrbisKernelModule module;
        Ps4SaveDataApi candidate = {0};
        if (!find_or_load_savedata(&module) || resolve_symbols(module, &candidate))
            return (int32_t)PS4_SAVE_DATA_NOT_INITIALIZED;
        resolved = candidate;
    }
    *api = resolved;
    return 0;
}
