"""Bound file operations across API, dashboard and Telegram in one worker."""

import time
from collections import OrderedDict, deque

from fastapi import HTTPException


class FileRateLimit:
    def __init__(self, limit=10, period=60, max_keys=8192):
        self.limit = limit
        self.period = period
        self.max_keys = max_keys
        self.buckets = OrderedDict()

    def consume(self, owner, ip=None):
        now = time.monotonic()
        cutoff = now - self.period
        while self.buckets and next(iter(self.buckets.values()))[-1] <= cutoff:
            self.buckets.popitem(last=False)
        keys = [("user", owner)]
        if ip is not None:
            keys.append(("ip", ip))
        for key in keys:
            bucket = self.buckets.get(key)
            if bucket is None:
                continue
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
        if len(self.buckets) + sum(key not in self.buckets for key in keys) > self.max_keys:
            return False
        for key in keys:
            self.buckets.setdefault(key, deque()).append(now)
            self.buckets.move_to_end(key)
        return True


def limit_http_files(request, owner):
    if not request.app.state.file_limits.consume(owner, request.client.host if request.client else None):
        raise HTTPException(429, "Слишком много операций с файлами. Попробуйте через минуту.",
                            headers={"Retry-After": "60"})
