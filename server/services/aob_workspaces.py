"""Bound disk use for chunked dashboard uploads."""

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from server.cheat_indexer import MAX_FILE
from server.formats.memory_image import MAX_IMAGE

LIMITS = {"json": MAX_FILE, "target": MAX_IMAGE, "source": MAX_IMAGE}
MAX_CHUNK = 4 * 1024**2
LIFETIME = 300


@dataclass
class Workspace:
    owner: int
    directory: TemporaryDirectory = field(default_factory=lambda: TemporaryDirectory(prefix="ps4cc-aob-"))
    created: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def path(self, name):
        return Path(self.directory.name) / name


class AobWorkspaces:
    def __init__(self):
        self.items = {}

    def create(self, owner):
        self.expire()
        if len(self.items) >= 4 or any(item.owner == owner for item in self.items.values()):
            raise HTTPException(429, "Сначала завершите текущий перенос или подождите пять минут.")
        identifier = secrets.token_urlsafe(16)
        self.items[identifier] = Workspace(owner)
        return identifier

    def find(self, owner, identifier):
        self.expire()
        workspace = self.items.get(identifier)
        if workspace is None or workspace.owner != owner or time.monotonic() - workspace.created >= LIFETIME:
            raise HTTPException(404, "Загрузка портера отсутствует или истекла.")
        if workspace.lock.locked():
            raise HTTPException(409, "Дождитесь завершения предыдущего запроса.")
        return workspace

    def discard(self, identifier):
        workspace = self.items.pop(identifier, None)
        if workspace:
            workspace.directory.cleanup()

    def expire(self):
        now = time.monotonic()
        for identifier, item in list(self.items.items()):
            if now - item.created >= LIFETIME and not item.lock.locked():
                self.discard(identifier)

    async def sweep(self):
        try:
            while True:
                self.expire()
                await asyncio.sleep(5)
        finally:
            for identifier in list(self.items):
                self.discard(identifier)
