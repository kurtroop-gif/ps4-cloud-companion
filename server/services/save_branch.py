"""Stream a game branch to disk without decrypting or unpacking its files."""

import shutil
import zipfile

from server.config import CHUNK_SIZE
from server.formats.archive_safety import safe_attachment

# Leave room for the Telegram request around the document.
MAX_BRANCH_BYTES = 48 * 1024**2
MAX_BRANCH_ENTRIES = zipfile.ZIP_FILECOUNT_LIMIT


class BranchUnavailable(ValueError):
    pass


def save_path(storage, owner, row):
    return storage / str(owner) / row["title_id"] / row["filename"]


def pack_save_branch(destination, storage, owner, rows):
    if not rows:
        raise BranchUnavailable("В этой игре больше нет сохранений.")
    paths = []
    total = 22
    for row in rows:
        path = save_path(storage, owner, row)
        name = safe_attachment(f"{row['id']}_{row['dir_name'] or 'save'}{path.suffix}")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise BranchUnavailable("Одна из версий больше недоступна. Обновите список.") from exc
        if size != row["size"] or not path.is_file():
            raise BranchUnavailable("Одна из версий недоступна. Обновите список.")
        total += size + 100 + 2 * len(name)
        if total > MAX_BRANCH_BYTES:
            raise BranchUnavailable("Вся ветка превышает лимит отправки в Telegram. Скачайте версии отдельно.")
        paths.append((path, name))

    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
        for path, name in paths:
            with path.open("rb") as source, archive.open(name, "w") as output:
                shutil.copyfileobj(source, output, CHUNK_SIZE)
    if destination.stat().st_size > MAX_BRANCH_BYTES:
        raise BranchUnavailable("Вся ветка превышает лимит отправки в Telegram. Скачайте версии отдельно.")
