#include "sav1.h"

#include <string.h>

typedef struct {
    PackerWalk walk;
    void *root;
    crypto_append append;
    void *sink;
    size_t bytes;
} Packer;

int packer_valid_path(const char *path)
{
    if (strpbrk(path, "\\:"))
        return 0;
    for (;;) {
        size_t len = strcspn(path, "/");
        if (!len || (len == 1 && path[0] == '.') || (len == 2 && !memcmp(path, "..", 2)))
            return 0;
        if (!path[len])
            return 1;
        path += len + 1;
    }
}

static int append_file(void *context, const char *path, size_t size,
                       crypto_read_at read, void *file)
{
    Packer *packer = context;
    size_t length = strlen(path);
    size_t remaining = PS4CS_MAX_SIZE - PS4CS_HEADER_SIZE - packer->bytes;
    if (length > PACKER_PATH_MAX || !packer_valid_path(path)
        || length + 6 > remaining || size > remaining - length - 6)
        return -1;
    uint8_t record[] = {(uint8_t)length, (uint8_t)(length >> 8), (uint8_t)size,
                        (uint8_t)(size >> 8), (uint8_t)(size >> 16), (uint8_t)(size >> 24)};
    if (packer->append(packer->sink, record, sizeof(record))
        || packer->append(packer->sink, (const uint8_t *)path, length))
        return -1;
    uint8_t buffer[4096];
    for (size_t offset = 0; offset < size;) {
        size_t n = size - offset;
        if (n > sizeof(buffer))
            n = sizeof(buffer);
        if (read(file, offset, buffer, n) || packer->append(packer->sink, buffer, n))
            return -1;
        offset += n;
    }
    packer->bytes += sizeof(record) + length + size;
    return 0;
}

static int produce(void *context, crypto_append append, void *sink)
{
    Packer *packer = context;
    const uint8_t end[] = {0, 0};
    packer->append = append;
    packer->sink = sink;
    packer->bytes = 4 + sizeof(end);
    if (append(sink, (const uint8_t *)"SAV1", 4) || packer->walk(packer->root, append_file, packer))
        return -1;
    return append(sink, end, sizeof(end));
}

int packer_seal(PackerWalk walk, void *root,
                const uint8_t key[PS4CS_KEY_SIZE], const uint8_t iv[PS4CS_IV_SIZE],
                crypto_write_at write, void *output, uint8_t scratch[PS4CS_CHUNK_SIZE],
                size_t *sealed_size)
{
    Packer packer = {.walk = walk, .root = root};
    return crypto_seal_generated(key, iv, produce, &packer, write, output, scratch, sealed_size);
}

#define MAX_RECORDS 4096

static int get_bytes(crypto_read_at read, void *source, size_t size, size_t *offset, uint8_t *data, size_t length)
{
    if (*offset > size || length > size - *offset || read(source, *offset, data, length))
        return -1;
    *offset += length;
    return 0;
}


int sav1_unpack(crypto_read_at read, void *source, size_t size, Sav1Record visit, void *context)
{
    size_t offset = 0;
    uint8_t bytes[4];
    if (get_bytes(read, source, size, &offset, bytes, 4) || memcmp(bytes, "SAV1", 4))
        return -1;
    for (unsigned records = 0; records <= MAX_RECORDS; ++records) {
        if (get_bytes(read, source, size, &offset, bytes, 2))
            return -1;
        size_t path_size = bytes[0] | (unsigned)bytes[1] << 8;
        if (!path_size)
            return records && offset == size ? 0 : -1;

        char path[PACKER_PATH_MAX + 1];
        if (records == MAX_RECORDS || path_size > PACKER_PATH_MAX
            || get_bytes(read, source, size, &offset, bytes, 4)
            || get_bytes(read, source, size, &offset, (uint8_t *)path, path_size)
            || memchr(path, '\0', path_size))
            return -1;
        size_t length = (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8
                      | (uint32_t)bytes[2] << 16 | (uint32_t)bytes[3] << 24;
        path[path_size] = '\0';
        if (length > size - offset || !packer_valid_path(path))
            return -1;

        if (visit(context, path, offset, length))
            return -1;
        offset += length;
    }
    return -1;
}
