#include "crypto.h"

#include <string.h>

#include "vendor/tiny-aes/aes.h"
#include "vendor/sha256/sha256.h"

_Static_assert(AES_KEYLEN == PS4CS_KEY_SIZE, "PS4CS requires AES-256");
_Static_assert(PS4CS_CHUNK_SIZE % AES_BLOCKLEN == 0, "CTR chunks must align");

typedef struct {
    struct AES_ctx aes;
    SHA256_CTX sha;
    uint8_t *scratch;
    crypto_write_at write;
    void *output;
    size_t buffered, encrypted;
} Seal;

static void clear_bytes(void *data, size_t size)
{
    volatile uint8_t *bytes = data;
    while (size--)
        *bytes++ = 0;
}

static int flush(Seal *seal)
{
    AES_CTR_xcrypt_buffer(&seal->aes, seal->scratch, seal->buffered);
    sha256_update(&seal->sha, seal->scratch, seal->buffered);
    if (seal->write(seal->output, PS4CS_HEADER_SIZE + seal->encrypted,
                    seal->scratch, seal->buffered))
        return -1;
    seal->encrypted += seal->buffered;
    seal->buffered = 0;
    return 0;
}

static void init(Seal *seal, const uint8_t *key, const uint8_t *iv,
                 crypto_write_at write, void *output, uint8_t *scratch)
{
    *seal = (Seal){.scratch = scratch, .write = write, .output = output};
    AES_init_ctx_iv(&seal->aes, key, iv);
    sha256_init(&seal->sha);
}

static int finish(Seal *seal, const uint8_t *iv)
{
    if (seal->buffered && flush(seal))
        return -1;
    uint8_t header[PS4CS_HEADER_SIZE];
    memcpy(header, PS4CS_MAGIC, PS4CS_MAGIC_SIZE);
    memcpy(header + PS4CS_MAGIC_SIZE, iv, PS4CS_IV_SIZE);
    sha256_final(&seal->sha, header + PS4CS_MAGIC_SIZE + PS4CS_IV_SIZE);
    return seal->write(seal->output, 0, header, sizeof(header));
}

int crypto_seal(const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                size_t payload_size, crypto_read_at read, void *input,
                crypto_write_at write, void *output, uint8_t scratch[PS4CS_CHUNK_SIZE])
{
    if (payload_size > PS4CS_MAX_SIZE - PS4CS_HEADER_SIZE)
        return -1;
    Seal seal;
    init(&seal, key, iv, write, output, scratch);
    int result = -1;
    while (seal.encrypted < payload_size) {
        seal.buffered = payload_size - seal.encrypted;
        if (seal.buffered > PS4CS_CHUNK_SIZE)
            seal.buffered = PS4CS_CHUNK_SIZE;
        if (read(input, seal.encrypted, scratch, seal.buffered) || flush(&seal))
            goto done;
    }
    result = finish(&seal, iv);
done:
    clear_bytes(&seal, sizeof(seal));
    clear_bytes(scratch, PS4CS_CHUNK_SIZE);
    return result;
}

static int append(void *context, const uint8_t *data, size_t size)
{
    Seal *seal = context;
    if (size > PS4CS_MAX_SIZE - PS4CS_HEADER_SIZE - seal->encrypted - seal->buffered)
        return -1;
    while (size) {
        size_t n = PS4CS_CHUNK_SIZE - seal->buffered;
        if (n > size)
            n = size;
        memcpy(seal->scratch + seal->buffered, data, n);
        seal->buffered += n;
        data += n;
        size -= n;
        if (seal->buffered == PS4CS_CHUNK_SIZE && flush(seal))
            return -1;
    }
    return 0;
}

int crypto_seal_generated(const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                          crypto_produce produce, void *source,
                          crypto_write_at write, void *output,
                          uint8_t scratch[PS4CS_CHUNK_SIZE], size_t *sealed_size)
{
    Seal seal;
    init(&seal, key, iv, write, output, scratch);
    int result = produce(source, append, &seal);
    if (!result)
        result = finish(&seal, iv);
    if (!result)
        *sealed_size = PS4CS_HEADER_SIZE + seal.encrypted;
    clear_bytes(&seal, sizeof(seal));
    clear_bytes(scratch, PS4CS_CHUNK_SIZE);
    return result;
}
static int hex(char ch)
{
    if (ch >= '0' && ch <= '9')
        return ch - '0';
    if (ch >= 'a' && ch <= 'f')
        return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F')
        return ch - 'A' + 10;
    return -1;
}

int crypto_parse_key(const char *hex_key, uint8_t key[PS4CS_KEY_SIZE])
{
    if (strlen(hex_key) != PS4CS_KEY_SIZE * 2)
        return -1;
    for (size_t i = 0; i < PS4CS_KEY_SIZE; ++i) {
        int high = hex(hex_key[2 * i]), low = hex(hex_key[2 * i + 1]);
        if (high < 0 || low < 0) {
            clear_bytes(key, PS4CS_KEY_SIZE);
            return -1;
        }
        key[i] = (uint8_t)(high * 16 + low);
    }
    return 0;
}

int crypto_open(const uint8_t key[PS4CS_KEY_SIZE], size_t container_size,
                crypto_read_at read, void *input, crypto_write_at write, void *output,
                uint8_t scratch[PS4CS_CHUNK_SIZE])
{
    uint8_t header[PS4CS_HEADER_SIZE], hash[PS4CS_SHA_SIZE];
    if (container_size < sizeof(header) || container_size > PS4CS_MAX_SIZE
        || read(input, 0, header, sizeof(header)) || memcmp(header, PS4CS_MAGIC, PS4CS_MAGIC_SIZE))
        return -1;
    struct AES_ctx aes;
    SHA256_CTX sha;
    AES_init_ctx_iv(&aes, key, header + PS4CS_MAGIC_SIZE);
    sha256_init(&sha);
    int result = -1;
    for (size_t offset = sizeof(header); offset < container_size;) {
        size_t size = container_size - offset;
        if (size > PS4CS_CHUNK_SIZE)
            size = PS4CS_CHUNK_SIZE;
        if (read(input, offset, scratch, size))
            goto done;
        sha256_update(&sha, scratch, size);
        AES_CTR_xcrypt_buffer(&aes, scratch, size);
        if (write(output, offset - sizeof(header), scratch, size))
            goto done;
        offset += size;
    }
    sha256_final(&sha, hash);
    if (!memcmp(hash, header + PS4CS_MAGIC_SIZE + PS4CS_IV_SIZE, sizeof(hash)))
        result = 0;
done:
    clear_bytes(&aes, sizeof(aes));
    clear_bytes(scratch, PS4CS_CHUNK_SIZE);
    return result;
}
