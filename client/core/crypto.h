#ifndef COMPANION_CRYPTO_H
#define COMPANION_CRYPTO_H

#include <stddef.h>
#include <stdint.h>

#define PS4CS_MAGIC "PS4CS\x01"
#define PS4CS_MAGIC_SIZE 6
#define PS4CS_KEY_SIZE 32
#define PS4CS_IV_SIZE 16
#define PS4CS_SHA_SIZE 32
#define PS4CS_HEADER_SIZE (PS4CS_MAGIC_SIZE + PS4CS_IV_SIZE + PS4CS_SHA_SIZE)
#define PS4CS_CHUNK_SIZE (64u * 1024u)
#define PS4CS_MAX_SIZE (30u * 1024u * 1024u)

typedef int (*crypto_read_at)(void *context, size_t offset, uint8_t *data, size_t size);
typedef int (*crypto_write_at)(void *context, size_t offset, const uint8_t *data, size_t size);

/*
 * Callbacks transfer exactly size bytes and return 0 on success.
 * Caller supplies non-overlapping input/output, 64 KiB scratch and a fresh
 * CSPRNG IV for each container. Write ciphertext first, then the header.
 * Publish the output only on success. SHA-256 covers ciphertext.
 */
int crypto_seal(const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                size_t payload_size, crypto_read_at read, void *input,
                crypto_write_at write, void *output, uint8_t scratch[PS4CS_CHUNK_SIZE]);

typedef int (*crypto_append)(void *context, const uint8_t *data, size_t size);
typedef int (*crypto_produce)(void *context, crypto_append append, void *sink);

/* Produces a container from a sequential source of initially unknown size. */
int crypto_seal_generated(const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                          crypto_produce produce, void *source,
                          crypto_write_at write, void *output,
                          uint8_t scratch[PS4CS_CHUNK_SIZE], size_t *sealed_size);

int crypto_parse_key(const char *hex_key, uint8_t key[PS4CS_KEY_SIZE]);

/* Output is provisional until the ciphertext digest is verified. */
int crypto_open(const uint8_t key[PS4CS_KEY_SIZE], size_t container_size,
                crypto_read_at read, void *input, crypto_write_at write, void *output,
                uint8_t scratch[PS4CS_CHUNK_SIZE]);

#endif
