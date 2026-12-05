"""Map bounded raw dumps or file-backed executable PS4 ELF64 segments."""

import os
import struct
from dataclasses import dataclass

MAX_IMAGE = 128 * 1024**2
ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")


@dataclass(frozen=True)
class Segment:
    offset: int
    address: int
    size: int
    zero_fill: int = 0


def image_segments(source, raw_base):
    size = os.fstat(source.fileno()).st_size
    if not 0 < size <= MAX_IMAGE:
        raise ValueError("Размер образа должен быть от 1 байта до 128 МиБ.")
    source.seek(0)
    header = source.read(ELF_HEADER.size)
    if not header.startswith(b"\x7fELF"):
        if not 0 <= raw_base <= (1 << 53) - size:
            raise ValueError("Некорректный базовый адрес дампа.")
        return [Segment(0, raw_base, size)]
    if len(header) != ELF_HEADER.size or header[4:7] != b"\x02\x01\x01":
        raise ValueError("Требуется little-endian ELF64.")
    _, _, machine, version, _, phoff, _, _, _, entsize, count, _, _, _ = ELF_HEADER.unpack(header)
    if machine != 62 or version != 1 or entsize != PROGRAM_HEADER.size or not 1 <= count <= 128:
        raise ValueError("Некорректная таблица сегментов ELF64.")
    if phoff < ELF_HEADER.size or phoff + count * entsize > size:
        raise ValueError("Таблица сегментов выходит за пределы файла.")
    source.seek(phoff)
    loads = []
    for _ in range(count):
        kind, flags, offset, address, _, filesz, memsz, _ = PROGRAM_HEADER.unpack(source.read(entsize))
        if kind != 1:
            continue
        if offset + filesz > size or filesz > memsz or address + memsz > 1 << 64:
            raise ValueError("Некорректный PT_LOAD.")
        loads.append((flags, offset, address, filesz, memsz))
    if not loads:
        raise ValueError("В ELF64 нет PT_LOAD.")
    base = min(item[2] for item in loads)
    segments = sorted((Segment(offset, address - base, filesz, memsz - filesz)
                       for _, offset, address, filesz, memsz in loads if memsz),
                      key=lambda item: item.address)
    if not any(item.size for item in segments) or any(
            item.address + item.size + item.zero_fill > 1 << 53 for item in segments):
        raise ValueError("В ELF64 нет поддерживаемых файловых сегментов.")
    if any(a.address + a.size + a.zero_fill > b.address for a, b in zip(segments, segments[1:])):
        raise ValueError("Сегменты ELF64 пересекаются.")
    return segments


def image_bytes(source, segments, address, size):
    for item in segments:
        relative = address - item.address
        if 0 <= relative and relative + size <= item.size:
            source.seek(item.offset + relative)
            return source.read(size)
    return b""

def is_zero_fill_range(segments, address, size):
    return any(segment.address + segment.size <= address
               and address + size <= segment.address + segment.size + segment.zero_fill
               for segment in segments)
