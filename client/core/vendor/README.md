| Source | Revision | License |
| --- | --- | --- |
| [tiny-AES-c](https://github.com/kokke/tiny-AES-c) | `23856752fbd139da0b8ca6e471a13d5bcc99a08d` | Unlicense |
| [Brad Conte SHA-256](https://github.com/B-Con/crypto-algorithms) | `cfbde48414baacf51fc7c74f275190881f037d32` | Public domain, as declared in the upstream README |
| [jsmn](https://github.com/zserge/jsmn) | `25647e692c7906b96ffd2b05ca54c097948e879c` | MIT |

The AES header selects AES-128 only when no other key size is configured.
The SHA-256 source uses the standard C string header and promotes the leading
input byte to an unsigned word before shifting it.
