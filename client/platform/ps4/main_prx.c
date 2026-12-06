#define _POSIX_C_SOURCE 200809L

#include "../../sync/worker.h"
#include "platform_ps4.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <orbis/libkernel.h>

/* Module parameters consumed by the OpenOrbis linker script and create-fself. */
__asm__(".pushsection .data.sce_module_param,\"aw\",@progbits\n"
        ".balign 8\n"
        ".quad 0x18, 0x13c13f4bf, 0x1000051\n"
        ".popsection\n");

enum { WORKER_STACK_SIZE = 512 * 1024 };
static OrbisPthread worker;
static atomic_bool stopping;
static int worker_started;

static void *worker_main(void *unused)
{
    (void)unused;
    WorkerLock lock;
    WorkerLockResult previous = WORKER_LOCK_ACQUIRED;
    int acquired = 0;
    while (!atomic_load(&stopping)) {
        WorkerLockResult result = worker_lock_acquire(&lock, COMPANION_DIR "/worker.lock");
        if (result == WORKER_LOCK_ERROR) {
            platform_log("Could not acquire worker lock");
            return NULL;
        }
        if (result == WORKER_LOCK_ACQUIRED || result == WORKER_LOCK_RECLAIMED) {
            if (result == WORKER_LOCK_RECLAIMED)
                platform_log("Stale worker lock reclaimed");
            acquired = 1;
            break;
        }
        if (result != previous)
            platform_log(result == WORKER_LOCK_STALE_BUSY
                ? "Worker heartbeat expired; waiting for the kernel lock to release"
                : "Cloud Companion worker already running in another process; retrying");
        previous = result;
        for (unsigned i = 0; i < 30 && !atomic_load(&stopping); ++i)
            platform_sleep_ms(100);
    }
    if (atomic_load(&stopping)) {
        if (acquired)
            worker_lock_release(&lock);
        return NULL;
    }
    platform_log("Worker entered");
    PlatformConfig *config = calloc(1, sizeof(*config));
    if (!config) {
        platform_log("Could not allocate worker configuration");
        worker_lock_release(&lock);
        return NULL;
    }
    sync_worker_run(COMPANION_DIR "/config.ini", COMPANION_DIR, COMPANION_DIR "/sync_state.txt",
                    config, &stopping, &lock);
    platform_ps4_http_shutdown();
    free(config);
    platform_log("Worker exited");
    worker_lock_release(&lock);
    return NULL;
}

/* Userland PRX lifecycle entry points for the GoldHEN plugin loader. */
__attribute__((visibility("hidden")))
int32_t module_start(int64_t args, const void *argp)
{
    (void)args;
    (void)argp;
    if (worker_started)
        return 0;
    platform_ps4_start_restore_clock();
    if (platform_ps4_prepare_dirs())
        return -1;
    platform_log("Starting Cloud Companion. Data and temporary directories ready.");
    atomic_store(&stopping, 0);
    OrbisPthreadAttr attr;
    if (scePthreadAttrInit(&attr)) {
        platform_log("Could not initialize worker thread attributes");
        return -1;
    }
    int result = scePthreadAttrSetstacksize(&attr, WORKER_STACK_SIZE);
    if (!result)
        result = scePthreadCreate(&worker, &attr, worker_main, NULL, "CloudCompanion");
    scePthreadAttrDestroy(&attr);
    if (result) {
        platform_log("Could not start worker thread");
        return -1;
    }
    worker_started = 1;
    return 0;
}

__attribute__((visibility("hidden")))
int32_t module_stop(int64_t args, const void *argp)
{
    (void)args;
    (void)argp;
    atomic_store(&stopping, 1);
    if (worker_started) {
        platform_log("Waiting for worker to stop");
        if (scePthreadJoin(worker, NULL)) {
            platform_log("Could not join worker thread");
            return -1;
        }
        platform_log("Worker stopped");
    }
    worker_started = 0;
    return 0;
}
