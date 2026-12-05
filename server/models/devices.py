import hashlib


def console_key(device_id):
    return hashlib.sha256(device_id.encode("ascii")).hexdigest() if device_id else "legacy"
