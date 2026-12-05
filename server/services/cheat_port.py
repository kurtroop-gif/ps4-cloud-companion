"""Conservative GoldHEN JSON retargeting. A mod is emitted only if all writes match."""

import json
import re

from server.cheat_indexer import MAX_FILE, hex_bytes, text
from server.formats.memory_image import image_bytes, image_segments, is_zero_fill_range
from server.security import TITLE_PATTERN
from server.services.aob import build_signature, compile_pattern, find_unique
from server.services.catalog import VERSION

MAX_WRITES = 32


def patch_address(write):
    offset = write["offset"]
    if isinstance(offset, str):
        if not re.fullmatch(r"(?:0[xX])?[a-fA-F0-9]{1,14}", offset):
            raise ValueError("INVALID_OFFSET")
        offset = int(offset, 16)
    if type(offset) is not int or not 0 <= offset < 1 << 53:
        raise ValueError("INVALID_OFFSET")
    return offset


def signature(write, on, off, source, segments):
    explicit = write.get("pattern") or write.get("signature")
    if isinstance(explicit, dict):
        pattern, delta = explicit["pattern"], explicit.get("patch_offset", 0)
    elif explicit is not None:
        pattern, delta = explicit, write.get("patch_offset", 0)
    else:
        sample = hex_bytes(write["sample"], 256) if "sample" in write else None
        delta = write.get("patch_offset", 0)
        if type(delta) is not int:
            raise ValueError("INVALID_PATTERN")
        if source is not None and sample is None:
            address = patch_address(write)
            if image_bytes(source, segments, address, len(off)) != off:
                raise ValueError("SOURCE_BYTES_MISMATCH")
            # A known patch offset supplies instruction-aligned context; use only valid prefixes.
            for length in range(32, len(off) - 1, -1):
                context = image_bytes(source, segments, address, length)
                if len(context) == length:
                    try:
                        derived = build_signature(on, off, context)
                        return compile_pattern(derived["pattern"]), 0
                    except ValueError:
                        continue
        derived = build_signature(on, off, sample, delta)
        pattern, delta = derived["pattern"], derived["patch_offset"]
    compiled = compile_pattern(pattern)
    if type(delta) is not int or not 0 <= delta <= len(compiled[0]) - len(off):
        raise ValueError("INVALID_PATTERN")
    if any(value is not None and value != byte for value, byte in zip(compiled[0][delta:], off)):
        raise ValueError("INVALID_PATTERN")
    return compiled, delta


def parse_write(write):
    if (write.get("section", 0) not in (0, "0", None) or write.get("unsupported")
            or set(write) - {"offset", "on", "off", "section", "unsupported", "pattern", "signature", "sample", "patch_offset"}):
        raise ValueError("UNSUPPORTED_WRITE")
    on, off = hex_bytes(write["on"], 256), hex_bytes(write["off"], 256)
    return patch_address(write), on, off


def port_write(write, on, off, target, target_segments, source, source_segments, matches):
    pattern, delta = signature(write, on, off, source, source_segments)
    cache_key = tuple(pattern[0])
    if cache_key not in matches:
        matches[cache_key] = find_unique(target, target_segments, pattern)
    address = matches[cache_key] + delta
    if image_bytes(target, target_segments, address, len(off)) != off:
        raise ValueError("TARGET_BYTES_MISMATCH")
    if len(image_bytes(target, target_segments, address, len(on))) != len(on):
        raise ValueError("TARGET_WRITE_OUTSIDE_FILE")
    return address


def port_mod(mod, name, target, segments, source, source_segments, matches):
    if mod.get("type", "checkbox") != "checkbox":
        raise ValueError("UNSUPPORTED_MOD")
    writes, spans, fixed_offsets = [], [], []
    for write in mod["memory"]:
        original, on, off = parse_write(write)
        size = max(len(on), len(off))
        if (not {"pattern", "signature", "sample", "patch_offset"}.intersection(write)
                and is_zero_fill_range(segments, original, size)):
            address = original
            fixed_offsets.append(f"0x{address:X}")
        else:
            address = port_write(write, on, off, target, segments, source, source_segments, matches)
        end = address + size
        if any(address < other_end and other_start < end for other_start, other_end in spans):
            raise ValueError("OVERLAPPING_WRITES")
        spans.append((address, end))
        writes.append({"offset": f"{address:X}", "on": on.hex().upper(), "off": off.hex().upper()})
    if len(fixed_offsets) == len(writes):
        raise ValueError("NO_AOB_ENTRY")
    return dict(mod, name=name, type="checkbox", memory=writes), fixed_offsets


def port_goldhen(document, target, title, version, *, source=None, target_base=0, source_base=0):
    if not TITLE_PATTERN.fullmatch(title) or not VERSION.fullmatch(version):
        raise ValueError("Укажите целевой Title ID и версию NN.NN.")
    raw = document.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError("JSON превышает 1 МиБ.")
    try:
        data = json.loads(raw)
        source_title = data.get("id") or data["title_id"]
        source_version = data["version"]
        if isinstance(source_version, str) and re.fullmatch(r"[0-9]\.[0-9]{2}", source_version):
            source_version = "0" + source_version
        if not TITLE_PATTERN.fullmatch(source_title) or not VERSION.fullmatch(source_version):
            raise ValueError
        mods, credits = data["mods"], data.get("credits", [])
        if not isinstance(mods, list) or not 1 <= len(mods) <= MAX_WRITES or not isinstance(credits, list):
            raise ValueError
        if any(not isinstance(mod, dict) or not isinstance(mod.get("memory"), list)
               or not mod["memory"] for mod in mods) or sum(len(mod["memory"]) for mod in mods) > MAX_WRITES:
            raise ValueError
        output = {"name": text(data["name"]), "id": title, "version": version,
                  "process": text(data.get("process", "eboot.bin"), 64),
                  "credits": [text(credit) for credit in credits[:16]], "mods": []}
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Некорректный JSON GoldHEN или больше 32 патчей.") from None

    target_segments = image_segments(target, target_base)
    source_segments = image_segments(source, source_base) if source else None
    matches, results = {}, []
    for mod in mods:
        try:
            name = text(mod["name"])
        except (KeyError, TypeError, ValueError):
            name = "Некорректное имя"
        try:
            updated, fixed_offsets = port_mod(mod, name, target, target_segments, source, source_segments, matches)
            output["mods"].append(updated)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            status = str(error)
            results.append({"name": name, "status": status if re.fullmatch("[A-Z_]+", status) else "INVALID_PATCH"})
        else:
            result = {"name": name, "status": "PORTED"}
            if fixed_offsets:
                offsets = ", ".join(fixed_offsets)
                result["warning"] = f"Code cave сохранён без изменения адреса ({offsets}). Проверьте переходы вручную."
            results.append(result)
    return {"file": output if output["mods"] else None, "results": results}
