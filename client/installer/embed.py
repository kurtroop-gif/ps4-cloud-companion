"""Generate the embedded PRX and HTTPS origin for the homebrew installer."""
import json
import re
import sys

origin = sys.argv[1]
if not re.fullmatch(r"https://[A-Za-z0-9][A-Za-z0-9.-]*(?::[0-9]{1,5})?", origin):
    sys.exit("Set INSTALL_BASE_URL to an HTTPS origin without a path.")
print(f"""
.section .rodata
.globl companion_prx, companion_prx_end, companion_url
companion_prx:
.incbin "cloud_companion.prx"
companion_prx_end:
companion_url:
.asciz {json.dumps(origin)}
""")
