import re

CODE_PATTERN = re.compile(r"[0-9]{6}")
TITLE_PATTERN = re.compile(r"CUSA[0-9]{5}")
PS4_MAGIC = b"PS4CS\x01"
ZIP_MAGIC = b"PK\x03\x04"
