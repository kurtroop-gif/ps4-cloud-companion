#define _POSIX_C_SOURCE 200809L

#include "worker_lock.h"
#include "platform.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <sys/file.h>
#include <unistd.h>

enum { HEARTBEAT_INTERVAL = 10, STALE_AFTER = 90 };

static int stale_owner(int fd, time_t now)
{
    char record[96] = {0}, extra;
    intmax_t pid, heartbeat;
    ssize_t length = pread(fd, record, sizeof(record) - 1, 0);
    if (length <= 0 || sscanf(record, "%jd %jd %c", &pid, &heartbeat, &extra) != 2
        || pid <= 0 || (intmax_t)(pid_t)pid != pid || heartbeat < 0)
        return 0;
    return (kill((pid_t)pid, 0) < 0 && errno == ESRCH)
        || heartbeat > now || now - heartbeat > STALE_AFTER;
}

int worker_lock_heartbeat(WorkerLock *lock)
{
    struct timespec now;
    if (platform_monotonic(&now))
        return -1;
    if (now.tv_sec < lock->next_heartbeat)
        return 0;
    char record[96];
    int length = snprintf(record, sizeof(record), "%jd %jd\n", (intmax_t)getpid(), (intmax_t)now.tv_sec);
    if (length < 0 || (size_t)length >= sizeof(record)
        || pwrite(lock->fd, record, (size_t)length, 0) != length || ftruncate(lock->fd, length))
        return -1;
    lock->next_heartbeat = now.tv_sec + HEARTBEAT_INTERVAL;
    return 0;
}

WorkerLockResult worker_lock_acquire(WorkerLock *lock, const char *path)
{
    int fd = open(path, O_CREAT | O_RDWR | O_NOFOLLOW, 0666);
    if (fd < 0)
        return WORKER_LOCK_ERROR;
    /* A suspended owner may resume mid-restore. Keep the kernel lock as the fence. */
    if (flock(fd, LOCK_EX | LOCK_NB)) {
        WorkerLockResult result = WORKER_LOCK_ERROR;
        if (errno == EWOULDBLOCK || errno == EAGAIN) {
            struct timespec now;
            result = !platform_monotonic(&now) && stale_owner(fd, now.tv_sec)
                ? WORKER_LOCK_STALE_BUSY : WORKER_LOCK_BUSY;
        }
        close(fd);
        return result;
    }

    struct timespec now;
    int stale = !platform_monotonic(&now) && stale_owner(fd, now.tv_sec);
    *lock = (WorkerLock){.fd = fd};
    if (worker_lock_heartbeat(lock)) {
        close(fd);
        return WORKER_LOCK_ERROR;
    }
    return stale ? WORKER_LOCK_RECLAIMED : WORKER_LOCK_ACQUIRED;
}

void worker_lock_release(WorkerLock *lock)
{
    if (ftruncate(lock->fd, 0))
        platform_log("Could not clear worker heartbeat");
    close(lock->fd);
}
