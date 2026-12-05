"""Build relocation masks from instruction-aligned x86-64 samples."""

from capstone import CS_ARCH_X86, CS_GRP_BRANCH_RELATIVE, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_EIP, X86_REG_RIP


def decode_mask(sample: bytes) -> list[bool]:
    if not 1 <= len(sample) <= 256:
        raise ValueError("Invalid AOB sample size")
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    mask = [True] * len(sample)
    consumed = 0
    for instruction in decoder.disasm(sample, 0):
        if instruction.address != consumed:
            break
        consumed += instruction.size
        if instruction.group(CS_GRP_BRANCH_RELATIVE):
            start = instruction.address + instruction.imm_offset
            mask[start:start + instruction.imm_size] = [False] * instruction.imm_size
        if any(op.type == X86_OP_MEM and op.mem.base in {X86_REG_RIP, X86_REG_EIP}
               for op in instruction.operands):
            start = instruction.address + instruction.disp_offset
            mask[start:start + instruction.disp_size] = [False] * instruction.disp_size
    if consumed != len(sample):
        raise ValueError("Sample must end at an instruction boundary")
    return mask


def build_signature(on: bytes, off: bytes, sample: bytes | None = None, patch_offset: int = 0):
    """Return a mask and a patch offset relative to its first byte."""
    if not 1 <= len(on) <= 256 or not 1 <= len(off) <= 256:
        raise ValueError("Patch bytes must be between 1 and 256 bytes")
    sample = off if sample is None else sample
    if not 0 <= patch_offset <= len(sample) - len(off) or sample[patch_offset:patch_offset + len(off)] != off:
        raise ValueError("Sample does not contain the original bytes at the patch offset")
    if patch_offset:
        decode_mask(sample[:patch_offset])
    decode_mask(off)
    mask = decode_mask(sample)
    if sum(mask) < 6 or not all(mask[patch_offset:patch_offset + len(off)]) or not all(decode_mask(on)):
        raise ValueError("Insufficient context or patch contains relative operands")
    return {"pattern": " ".join(f"{byte:02X}" if known else "??" for byte, known in zip(sample, mask)),
            "patch_offset": patch_offset}


def compile_pattern(value):
    """Compile GoldHEN byte wildcards and choose a fixed search anchor."""
    import re

    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("INVALID_PATTERN")
    parts = value.split()
    if not 1 <= len(parts) <= 256:
        raise ValueError("INVALID_PATTERN")
    pattern = []
    anchors = []
    start = 0
    anchor = bytearray()
    for index, token in enumerate(parts):
        if token in {"?", "??", "**"}:
            pattern.append(None)
            if anchor:
                anchors.append((start, bytes(anchor)))
                anchor.clear()
        elif re.fullmatch("[0-9a-fA-F]{2}", token):
            byte = int(token, 16)
            pattern.append(byte)
            if not anchor:
                start = index
            anchor.append(byte)
        else:
            raise ValueError("INVALID_PATTERN")
    if anchor:
        anchors.append((start, bytes(anchor)))
    if sum(item is not None for item in pattern) < 4 or not anchors:
        raise ValueError("INVALID_PATTERN")
    anchor_offset, anchor_bytes = max(anchors, key=lambda item: len(item[1]))
    return pattern, anchor_offset, anchor_bytes


def find_unique(source, segments, pattern):
    """Scan file-backed windows with overlap, counting each address once."""
    from server.config import CHUNK_SIZE

    values, anchor_offset, anchor = pattern
    match = None
    fixed = [(index, value) for index, value in enumerate(values) if value is not None]
    candidates = 0
    step = CHUNK_SIZE - len(values) + 1
    for segment in segments:
        for start in range(0, max(0, segment.size - len(values) + 1), step):
            source.seek(segment.offset + start)
            window = source.read(min(CHUNK_SIZE, segment.size - start))
            hit = window.find(anchor, anchor_offset)
            while hit >= 0:
                offset = hit - anchor_offset
                if offset >= step or offset + len(values) > len(window):
                    break
                candidates += 1
                if candidates > 50_000:
                    raise ValueError("SEARCH_LIMIT")
                if all(window[offset + index] == value for index, value in fixed):
                    address = segment.address + start + offset
                    if match is not None:
                        raise ValueError("AMBIGUOUS")
                    match = address
                hit = window.find(anchor, hit + 1)
    if match is None:
        raise ValueError("NOT_FOUND")
    return match
