import io
import struct
import zipfile

SOURCE = "CUSA00900"
TARGET = "CUSA00207"
PAYLOAD = bytes(range(256)) * 300
ROOT = "save/"


def make_sfo(title, name=b"Bloodborne"):
    keys = b"TITLE\0TITLE_ID\0"
    name += b"\0"
    title = title.encode() + b"\0"
    entries = struct.pack("<HHIIIHHIII", 0, 0x204, len(name), len(name), 0,
                          6, 0x204, len(title), len(title), len(name))
    return struct.pack("<4s4I", b"\0PSF", 0x101, 52, 52 + len(keys), 2) + entries + keys + name + title


def files():
    return {ROOT + "sce_sys/param.sfo": make_sfo(SOURCE),
            ROOT + "sce_sys/keystone": b"source key",
            ROOT + "progress/data.bin": PAYLOAD}


def make_zip(entries=None):
    with io.BytesIO() as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, data in (entries or files()).items():
                archive.writestr(name, data)
        return stream.getvalue()


def make_sav1():
    with io.BytesIO() as stream:
        stream.write(b"SAV1")
        for name, data in files().items():
            path = name.encode()
            stream.write(struct.pack("<HI", len(path), len(data)))
            stream.write(path)
            stream.write(data)
        stream.write(b"\0\0")
        return stream.getvalue()
