"""Transform a cleartext save ZIP or a SAV1 stream decrypted on the client."""

import io
import struct
import zipfile

from server.config import CHUNK_SIZE
from server.formats.archive_safety import SaveFormatError
from server.formats.sav1 import open_save
from server.formats.sfo import resign_sfo, title_field
from server.security import TITLE_PATTERN


def inspect_save(source) -> str:
    with open_save(source) as archive:
        _, _, sfo = archive.metadata()
        return title_field(sfo)[0]


def convert_save(source, output, target_title_id, donor_keystone_bytes=None,
                 donor_sfo_bytes=None, *, expected_source=None):
    if not TITLE_PATTERN.fullmatch(target_title_id):
        raise SaveFormatError("Invalid target TitleID")
    if donor_keystone_bytes is not None and not 1 <= len(donor_keystone_bytes) <= CHUNK_SIZE:
        raise SaveFormatError("Invalid donor keystone")
    with open_save(source) as archive:
        sfo_key, keystone_key, sfo = archive.metadata()
        source_title, offset = title_field(sfo)
        if expected_source is not None and source_title != expected_source:
            raise SaveFormatError("Save TitleID changed")
        if donor_sfo_bytes is None:
            sfo = sfo[:offset] + target_title_id.encode("ascii") + sfo[offset + 9:]
        else:
            if title_field(donor_sfo_bytes)[0] != target_title_id:
                raise SaveFormatError("Donor SFO does not match the target TitleID")
            sfo = donor_sfo_bytes
        replacements = {sfo_key: sfo}
        if donor_keystone_bytes is not None:
            replacements[keystone_key] = donor_keystone_bytes

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as result:
            for key, entry in archive.entries.items():
                with result.open(entry[0], "w") as member:
                    if key in replacements:
                        member.write(replacements[key])
                    else:
                        archive.copy(entry, member)


def re_region_save(archive_bytes, target_title_id, donor_keystone_bytes=None, donor_sfo_bytes=None):
    with io.BytesIO(archive_bytes) as source, io.BytesIO() as output:
        convert_save(source, output, target_title_id, donor_keystone_bytes, donor_sfo_bytes)
        return output.getvalue()

def donor_keystone(source, title):
    with open_save(source) as archive:
        _, path, sfo = archive.metadata()
        if archive.zip is None or title_field(sfo)[0] != title or archive.entries[path][1] != 96:
            raise SaveFormatError("Invalid donor keystone")
        with io.BytesIO() as data:
            archive.copy(archive.entries[path], data)
            value = data.getvalue()
        if not value.startswith(b"keystone"):
            raise SaveFormatError("Invalid donor keystone")
        return value


def resign_archive(source, output=None, account_id=None, target=None, *, sav1=False, keystone=None, cloud_title=None):
    with open_save(source, cloud=cloud_title is not None) as archive:
        if (archive.zip is None) != (cloud_title is not None):
            raise SaveFormatError("Unexpected save format")
        sfo_path, keystone_path, sfo = archive.metadata(require_keystone=False)
        info = resign_sfo(sfo, cloud_title=cloud_title)
        if cloud_title is not None and (info["title_id"] != cloud_title or sfo_path != "sce_sys/param.sfo"):
            raise SaveFormatError("Cloud save metadata does not match the source.")
        if output is None:
            return info
        updated = resign_sfo(sfo, account_id, target, cloud_title=cloud_title)
        prefix = sfo_path.removesuffix("sce_sys/param.sfo")
        if sav1:
            output.write(b"SAV1")
            for key, entry in archive.entries.items():
                if entry[3]:
                    continue
                if not key.startswith(prefix):
                    raise SaveFormatError("Files outside the save root")
                name = key[len(prefix):].encode("utf-8")
                if not 1 <= len(name) <= 511:
                    raise SaveFormatError("Save path too long")
                output.write(struct.pack("<HI", len(name), entry[1]))
                output.write(name)
                if key == sfo_path:
                    output.write(updated)
                else:
                    archive.copy(entry, output)
            output.write(b"\0\0")
        else:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as result:
                for key, entry in archive.entries.items():
                    with result.open(entry[0], "w") as member:
                        if key == sfo_path:
                            member.write(updated)
                        elif key == keystone_path and keystone is not None:
                            member.write(keystone)
                        else:
                            archive.copy(entry, member)
                if keystone is not None and keystone_path not in archive.entries:
                    result.writestr(keystone_path, keystone)
        return info
