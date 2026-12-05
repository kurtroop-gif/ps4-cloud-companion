"""Streaming PS4CS v1 decryption and sealing for explicit recovery."""

import hashlib
import hmac
import io
import re
import secrets

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from server.config import CHUNK_SIZE, MAX_UPLOAD_SIZE
from server.formats.archive_safety import SaveFormatError
from server.security import PS4_MAGIC

HEADER_SIZE = len(PS4_MAGIC) + 16 + 32
KEY_PATTERN = re.compile(rb"[A-Fa-f0-9]{64}")


def recovery_key(value):
    if not KEY_PATTERN.fullmatch(value):
        raise SaveFormatError("Ключ должен содержать 64 шестнадцатеричных символа.")
    return bytearray.fromhex(value.decode("ascii"))


def ctr(key, iv, offset=0):
    counter = (int.from_bytes(iv, "big") + offset // 16) % (1 << 128)
    return Cipher(algorithms.AES(key), modes.CTR(counter.to_bytes(16, "big")))


class DecryptedSave:
    """Seekable, bounded reader. Plaintext SAV1 never needs a staging file."""

    def __init__(self, source, key):
        self.source = source
        self.size = source.seek(0, io.SEEK_END) - HEADER_SIZE
        source.seek(0)
        header = source.read(HEADER_SIZE)
        if not 0 < self.size <= MAX_UPLOAD_SIZE - HEADER_SIZE or not header.startswith(PS4_MAGIC):
            raise SaveFormatError("Некорректный контейнер PS4CS.")
        self.iv = header[6:22]
        self.key = key
        checksum = hashlib.sha256()
        remaining = self.size
        while remaining:
            chunk = source.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                raise SaveFormatError("Контейнер обрезан.")
            checksum.update(chunk)
            remaining -= len(chunk)
        if not hmac.compare_digest(header[22:], checksum.digest()):
            raise SaveFormatError("Контейнер повреждён.")
        self.position = 0
        self.decryptor = None

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}[whence]
        position = base + offset
        if not 0 <= position <= self.size:
            raise SaveFormatError("Некорректное смещение SAV1.")
        if position != self.position:
            self.position = position
            self.decryptor = None
        return position

    def read(self, size):
        if not 0 <= size <= CHUNK_SIZE:
            raise SaveFormatError("Некорректный размер чтения SAV1.")
        size = min(size, self.size - self.position)
        if not size:
            return b""
        if self.decryptor is None:
            self.source.seek(HEADER_SIZE + self.position)
            self.decryptor = ctr(self.key, self.iv, self.position).decryptor()
            self.decryptor.update(bytes(self.position % 16))
        ciphertext = self.source.read(size)
        if len(ciphertext) != size:
            raise SaveFormatError("Контейнер обрезан.")
        self.position += size
        return self.decryptor.update(ciphertext)


class SealedSave:
    """Write SAV1 into an encrypted PS4CS container with a fresh IV."""

    def __init__(self, output, key):
        self.output = output
        self.iv = secrets.token_bytes(16)
        self.encryptor = ctr(key, self.iv).encryptor()
        self.checksum = hashlib.sha256()
        self.size = HEADER_SIZE
        output.write(bytes(HEADER_SIZE))

    def write(self, data):
        self.size += len(data)
        if self.size > MAX_UPLOAD_SIZE:
            raise SaveFormatError("Пакет превышает 30 МиБ.")
        ciphertext = self.encryptor.update(bytes(data))
        self.checksum.update(ciphertext)
        self.output.write(ciphertext)
        return len(data)

    def finish(self):
        self.encryptor.finalize()
        self.output.seek(0)
        self.output.write(PS4_MAGIC + self.iv + self.checksum.digest())
