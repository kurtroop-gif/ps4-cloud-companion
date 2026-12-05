#ifndef COMPANION_PACKER_H
#define COMPANION_PACKER_H

#include "crypto.h"

#define PACKER_PATH_MAX 511

int packer_valid_path(const char *path);

typedef int (*PackerFile)(void *context, const char *path, size_t size,
                          crypto_read_at read, void *file);
typedef int (*PackerWalk)(void *root, PackerFile visit, void *context);

/*
 * SAV1 payload, then repeated little-endian (u16 path bytes, u32 data bytes),
 * relative path (no NUL), and file bytes without compression. A zero u16 ends
 * the stream. Only regular file records are represented.
 */
int packer_seal(PackerWalk walk, void *root,
                const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                crypto_write_at write, void *output, uint8_t scratch[PS4CS_CHUNK_SIZE],
                size_t *sealed_size);

/* Called only for validated records. offset and length refer to the source. */
typedef int (*Sav1Record)(void *context, char *path, size_t offset, size_t length);
int sav1_unpack(crypto_read_at read, void *source, size_t size, Sav1Record visit, void *context);

#endif
