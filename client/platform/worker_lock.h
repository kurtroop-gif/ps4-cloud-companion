#ifndef COMPANION_WORKER_LOCK_H
#define COMPANION_WORKER_LOCK_H

#include <time.h>

typedef struct {
    int fd;
    time_t next_heartbeat;
} WorkerLock;

typedef enum {
    WORKER_LOCK_ERROR = -1,
    WORKER_LOCK_ACQUIRED,
    WORKER_LOCK_RECLAIMED,
    WORKER_LOCK_BUSY,
    WORKER_LOCK_STALE_BUSY,
} WorkerLockResult;

WorkerLockResult worker_lock_acquire(WorkerLock *lock, const char *path);
int worker_lock_heartbeat(WorkerLock *lock);
void worker_lock_release(WorkerLock *lock);

#endif
