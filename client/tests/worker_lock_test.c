#define _POSIX_C_SOURCE 200809L

#include "../platform/platform.h"
#include "../platform/worker_lock.h"

#include <assert.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

void test_worker_lock(void)
{
    char path[] = "/tmp/companion-worker-lock-XXXXXX";
    int file = mkstemp(path);
    assert(file >= 0);
    close(file);

    int ready[2];
    assert(!pipe(ready));
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        close(ready[0]);
        WorkerLock owner;
        assert(worker_lock_acquire(&owner, path) == WORKER_LOCK_ACQUIRED);
        struct timespec now;
        assert(!platform_monotonic(&now));
        assert(dprintf(ready[1], "R") == 1);
        for (;;)
            pause();
    }
    close(ready[1]);
    char signal_byte;
    assert(read(ready[0], &signal_byte, 1) == 1);
    close(ready[0]);

    WorkerLock lock;
    assert(worker_lock_acquire(&lock, path) == WORKER_LOCK_BUSY);
    FILE *record = fopen(path, "r+");
    assert(record);
    struct timespec now;
    assert(!platform_monotonic(&now));
    assert(fprintf(record, "%jd %jd\n", (intmax_t)child, (intmax_t)now.tv_sec + 1000) > 0);
    assert(!fflush(record));
    assert(!ftruncate(fileno(record), ftell(record)));
    assert(!fclose(record));
    assert(worker_lock_acquire(&lock, path) == WORKER_LOCK_STALE_BUSY);

    assert(!kill(child, SIGKILL));
    assert(waitpid(child, NULL, 0) == child);
    assert(worker_lock_acquire(&lock, path) == WORKER_LOCK_RECLAIMED);
    lock.next_heartbeat = 0;
    assert(!worker_lock_heartbeat(&lock));
    worker_lock_release(&lock);
    assert(worker_lock_acquire(&lock, path) == WORKER_LOCK_ACQUIRED);
    worker_lock_release(&lock);
    assert(!unlink(path));
}
