#define _POSIX_C_SOURCE 200809L
#undef NDEBUG

#include "../core/aob.h"
#include "../core/crypto.h"
#include "../core/sav1.h"
#include "../core/sfo.h"
#include "../sync/backup.h"
#include "../sync/cheats.h"
#include "../sync/safety_net.h"
#include "../sync/restore.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MULTI_SIZE (PS4CS_CHUNK_SIZE + 31)

static uint8_t scratch[PS4CS_CHUNK_SIZE];

void test_sync_storage(void);

static void from_hex(const char *hex, uint8_t *bytes, size_t size)
{
    assert(strlen(hex) == 2 * size);
    for (size_t i = 0; i < size; ++i) {
        unsigned value;
        assert(sscanf(hex + i * 2, "%2x", &value) == 1);
        bytes[i] = (uint8_t)value;
    }
}

static int read_memory(void *context, size_t offset, uint8_t *data, size_t size)
{
    memcpy(data, (const uint8_t *)context + offset, size);
    return 0;
}

static int write_memory(void *context, size_t offset, const uint8_t *data, size_t size)
{
    memcpy((uint8_t *)context + offset, data, size);
    return 0;
}

static int read_pattern(void *context, size_t offset, uint8_t *data, size_t size)
{
    (void)context;
    for (size_t i = 0; i < size; ++i)
        data[i] = (uint8_t)((offset + i) % 251);
    return 0;
}

static int write_file(void *context, size_t offset, const uint8_t *data, size_t size)
{
    FILE *file = context;
    return fseek(file, (long)offset, SEEK_SET) || fwrite(data, 1, size, file) != size;
}

static void test_crypto(void)
{
    /* NIST SP 800-38A F.5.5 and SHA-256 of the expected ciphertext. */
    uint8_t key[32], iv[16], plaintext[64], expected[64], digest[32];
    uint8_t output[PS4CS_HEADER_SIZE + sizeof(plaintext)];
    from_hex("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4", key, sizeof(key));
    from_hex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff", iv, sizeof(iv));
    from_hex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51"
             "30c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
             plaintext, sizeof(plaintext));
    from_hex("601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c52b"
             "0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6",
             expected, sizeof(expected));
    from_hex("663131a07e9ec56a0c7d066bbc44fd4eefa4bae97ceeb2701f53d2153e82ffa5",
             digest, sizeof(digest));
    assert(!crypto_seal(key, iv, sizeof(plaintext), read_memory, plaintext,
                        write_memory, output, scratch));
    assert(!memcmp(output, "PS4CS\x01", 6));
    assert(!memcmp(output + 6, iv, sizeof(iv)));
    assert(!memcmp(output + 22, digest, sizeof(digest)));
    assert(!memcmp(output + PS4CS_HEADER_SIZE, expected, sizeof(expected)));

    /* Independent OpenSSL/hashlib fixture crosses the 64 KiB CTR boundary. */
    FILE *file = tmpfile();
    assert(file);
    assert(!crypto_seal(key, iv, MULTI_SIZE, read_pattern, NULL, write_file, file, scratch));
    from_hex("731cbed3974d0511b053eadd454a25e8801f465ecfec3cba5357d856c5a751fd",
             digest, sizeof(digest));
    assert(!fseek(file, 22, SEEK_SET));
    assert(fread(output, 1, sizeof(digest), file) == sizeof(digest));
    assert(!memcmp(output, digest, sizeof(digest)));
    assert(!fclose(file));
}

static void test_aob(void)
{
    AobPattern pattern;
    uint8_t data[] = {0x48, 0, 0x5c, 1, 2, 0x57, 0x48, 0x89, 0x5c, 0, 255, 0x57};
    assert(!aob_compile(" 48 89 5c ?? ?? 57 ", &pattern));
    assert(aob_find(data, sizeof(data), &pattern) == 6);
    assert(aob_find(data, sizeof(data) - 1, &pattern) == SIZE_MAX);
    assert(!aob_compile("?? ??", &pattern));
    assert(aob_find(data, 1, &pattern) == SIZE_MAX);
    assert(aob_find(data, 2, &pattern) == 0);
    assert(!aob_compile("0a ??", &pattern));
    assert(aob_find((uint8_t[]){0, 0x0a, 2}, 3, &pattern) == 1);
    assert(aob_compile("48 ?5", &pattern) == -1);
    assert(aob_compile("", &pattern) == -1);
}

static void test_protocol(void)
{
    char out[PROTOCOL_UPLOAD_PATH_SIZE];
    Pairing pairing;
    UploadResult result;
    assert(protocol_private_http("http://192.168.44.10:8010"));
    assert(protocol_private_http("http://172.16.1.2/"));
    assert(!protocol_private_http("http://192.168.44.10:8010@evil.example"));
    assert(!protocol_private_http("http://192.168.44.10.evil.example"));
    assert(!protocol_private_http("http://172.32.1.2"));
    assert(!protocol_private_http("https://192.168.44.10"));
    RestoreJob job;
    assert(!protocol_parse_restore("{\"id\":7,\"slot\":\"AutoSave.0\",\"save_id\":0}", &job));
    assert(job.id == 7 && !job.save_id && !strcmp(job.slot, "AutoSave.0") && !job.account_id[0]);
    assert(!protocol_parse_restore("{\"id\":7,\"slot\":\"AutoSave.0\",\"save_id\":0,"
                                   "\"account_id\":\"0123456789abcdef\"}", &job));
    assert(!strcmp(job.account_id, "0123456789abcdef"));
    assert(protocol_parse_restore("{\"id\":7,\"slot\":\"../bad\",\"save_id\":1}", &job));
    assert(!protocol_parse_restore("{\"id\":8,\"slot\":\"Slot.3\",\"save_id\":1,"
                                   "\"title_id\":\"CUSA11995\"}", &job));
    assert(!strcmp(job.title_id, "CUSA11995"));
    assert(protocol_parse_restore("{\"id\":8,\"slot\":\"Slot.3\",\"save_id\":1,"
                                  "\"title_id\":\"../BAD000\"}", &job));
    ConsoleProfile profile = {.id = 1, .name = "IMBA", .account_id = "0123456789abcdef"};
    assert(!protocol_profiles_json(out, sizeof(out), &profile, 1));
    assert(!strcmp(out, "[{\"ps4_user_id\":1,\"ps4_user_name\":\"IMBA\",\"account_id\":\"0123456789abcdef\"}]"));
    assert(!protocol_init_json(out, sizeof(out), "mock \" tab\t"));
    assert(!strcmp(out, "{\"console_name\":\"mock \\\" tab\\u0009\"}"));
    assert(protocol_init_json(out, 2, NULL) == -1);
    assert(!protocol_upload_path(out, sizeof(out), "CUSA00123", "Save & café"));
    assert(!strcmp(out, "/saves/upload?title_id=CUSA00123&game_name=Save%20%26%20caf%C3%A9"));
    assert(protocol_upload_path(out, sizeof(out), "CUSA12/34", "Game") == -1);
    assert(protocol_parse_init("{\"code\":\"123456\"}", &pairing) == -1);
    assert(protocol_parse_poll("{\"status\":\"pending\"}", out) == POLL_PENDING);
    assert(protocol_parse_poll("{\"nested\":{\"status\":\"pending\"}}", out) == POLL_INVALID);
    assert(protocol_parse_poll("{\"status\":\"pending\",\"status\":\"linked\"}", out) == POLL_INVALID);
    assert(protocol_parse_upload("{\"id\":18446744073709551616,\"size\":1,\"title_id\":\"CUSA12345\"}",
                                 &result) == -1);
}

static const uint8_t sample_sfo[] = {
    0,'P','S','F', 1,1,0,0, 52,0,0,0, 68,0,0,0, 2,0,0,0,
    0,0,4,2, 14,0,0,0, 16,0,0,0, 0,0,0,0,
    6,0,4,2, 10,0,0,0, 12,0,0,0, 16,0,0,0,
    'T','I','T','L','E',0, 'T','I','T','L','E','_','I','D',0,0,
    'T','h','e',' ','W','i','t','c','h','e','r',' ','3',0,0,0,
    'C','U','S','A','0','0','2','3','4',0,0,0,
};

static void test_sfo(void)
{
    SfoMetadata info;
    assert(!sfo_parse(read_memory, (void *)sample_sfo, sizeof(sample_sfo), &info));
    assert(!strcmp(info.title, "The Witcher 3"));
    assert(info.has_title_id && !strcmp(info.title_id, "CUSA00234"));
    assert(sfo_parse_save(read_memory, (void *)sample_sfo, sizeof(sample_sfo), "CUSA11995", &info));
    assert(sfo_parse(read_memory, (void *)sample_sfo, sizeof(sample_sfo) - 1, &info));
    uint8_t wrong[sizeof(sample_sfo)];
    memcpy(wrong, sample_sfo, sizeof(wrong));
    wrong[36] = 255;
    assert(sfo_parse(read_memory, wrong, sizeof(wrong), &info));
    memcpy(wrong, sample_sfo, sizeof(wrong));
    wrong[88] = 'x';
    assert(sfo_parse(read_memory, wrong, sizeof(wrong), &info));

    uint8_t account_sfo[] = {
        0,'P','S','F', 1,1,0,0, 36,0,0,0, 47,0,0,0, 1,0,0,0,
        0,0,4,0, 8,0,0,0, 8,0,0,0, 0,0,0,0,
        'A','C','C','O','U','N','T','_','I','D',0,
        0xef,0xcd,0xab,0x89,0x67,0x45,0x23,0x01,
    };
    assert(!sfo_parse_save(read_memory, account_sfo, sizeof(account_sfo), "CUSA00234", &info));
    assert(!info.has_title_id && !strcmp(info.account_id, "0123456789abcdef"));
    assert(sfo_parse_save(read_memory, account_sfo, sizeof(account_sfo) - 1, "CUSA00234", &info));
    uint8_t list_sfo[] = {
        0,'P','S','F', 1,1,0,0, 36,0,0,0, 56,0,0,0, 1,0,0,0,
        0,0,4,4, 4,0,0,0, 4,0,0,0, 0,0,0,0,
        'S','A','V','E','D','A','T','A','_','L','I','S','T','_','P','A','R','A','M',0,
        0x78,0x56,0x34,0x12,
    };
    assert(!sfo_parse_save(read_memory, list_sfo, sizeof(list_sfo), "CUSA00234", &info));
    assert(info.has_user_param && info.user_param == 0x12345678);
    account_sfo[32] = 248;
    assert(sfo_parse_save(read_memory, account_sfo, sizeof(account_sfo), "CUSA00234", &info));
}

static int walk_fixture(void *root, PackerFile visit, void *context)
{
    uint8_t data[] = {1, 2, 3};
    const char *name = root;
    if (visit(context, name, sizeof(data), read_memory, data))
        return -1;
    return visit(context, "empty", 0, read_memory, NULL);
}

static void test_packer(void)
{
    uint8_t key[PS4CS_KEY_SIZE] = {0}, iv[PS4CS_IV_SIZE] = {0};
    uint8_t payload[] = {
        'S','A','V','1',
        3,0, 3,0,0,0, 'a','/','b', 1,2,3,
        5,0, 0,0,0,0, 'e','m','p','t','y', 0,0,
    };
    uint8_t expected[PS4CS_HEADER_SIZE + sizeof(payload)], sealed[sizeof(expected)];
    size_t size;
    assert(!crypto_seal(key, iv, sizeof(payload), read_memory, payload, write_memory, expected, scratch));
    assert(!packer_seal(walk_fixture, "a/b", key, iv, write_memory, sealed, scratch, &size));
    assert(size == sizeof(expected) && !memcmp(sealed, expected, size));
    assert(packer_seal(walk_fixture, "a/../b", key, iv, write_memory, sealed, scratch, &size));
}

static int visit_save(void *context, const char *name)
{
    assert(!strcmp(name, "CUSA00234"));
    ++*(int *)context;
    return 0;
}

static void integration(const char *base_url, const char *config_path, const char *save_root)
{
    Pairing pairing;
    PlatformConfig config = {0}, reloaded;
    assert(!platform_read_config(config_path, &config));
    assert(!strcmp(config.base_url, base_url));
    assert(config.poll_interval == 5);
    assert(strlen(save_root) < sizeof(config.saves_root));
    strcpy(config.saves_root, save_root);
    assert(!companion_begin(config.base_url, "Linux Mock PS4", &pairing));
    assert(companion_poll(config.base_url, &pairing, config.api_token) == POLL_PENDING);
    printf("%s\n", pairing.code);
    fflush(stdout);

    PollStatus status = POLL_PENDING;
    const struct timespec interval = {.tv_nsec = 100000000};
    for (int attempt = 0; attempt < 50 && status == POLL_PENDING; ++attempt) {
        nanosleep(&interval, NULL);
        status = companion_poll(config.base_url, &pairing, config.api_token);
    }
    assert(status == POLL_LINKED);
    assert(!platform_write_config(config_path, &config));
    assert(!platform_read_config(config_path, &reloaded));
    assert(!strcmp(config.api_token, reloaded.api_token));
    assert(!strcmp(config.base_url, reloaded.base_url));
    assert(!strcmp(config.saves_root, reloaded.saves_root));
    assert(reloaded.poll_interval == config.poll_interval);

    int count = 0;
    assert(!platform_save_dirs(reloaded.saves_root, visit_save, &count));
    assert(count == 1);

    int written = snprintf(reloaded.backup_dir, sizeof(reloaded.backup_dir), "%s/CUSA00234", save_root);
    assert(written > 0 && (size_t)written < sizeof(reloaded.backup_dir));
    memset(reloaded.save_key, '0', 64);
    UploadResult upload;
    assert(!platform_backup(&reloaded, &upload));
    printf("%llu\n", (unsigned long long)upload.id);
}

static const AobTarget eu_target = {
    "CUSA00207", "01.04", "Bloodborne", "fixture.bin", 0x1000
};

static void shifted_text(uint8_t text[256])
{
    memset(text, 0xcc, 256);
    const uint8_t sample[] = {
        0x55, 0x48, 0x89, 0xe5, 0xe8, 0x99, 0x88, 0x77, 0x66,
        0x48, 0x8d, 0x05, 0x44, 0x55, 0x66, 0x77, 0xc3,
    };
    memcpy(text + 31 + 128, sample, sizeof(sample));
}

static void test_porter(void)
{
    uint8_t text[256];
    shifted_text(text);
    AobWrite patch = {
        "55 48 89 E5 E8 ?? ?? ?? ?? 48 8D 05 ?? ?? ?? ?? C3", "909090", "4889E5", 1
    };
    AobCheat cheat = {"Example \"Patch\"", &patch, 1};
    FILE *output = tmpfile();
    assert(output);
    size_t ported;
    assert(!aob_port_cheats(text, sizeof(text), &eu_target, &cheat, 1, output, &ported));
    assert(ported == 1);
    rewind(output);
    char json[512] = {0};
    assert(fread(json, 1, sizeof(json) - 1, output));
    assert(strstr(json, "\"id\":\"CUSA00207\"") && strstr(json, "\"version\":\"01.04\""));
    assert(strstr(json, "\"offset\":\"10A0\"") && strstr(json, "\"off\":\"4889E5\""));
    memcpy(text, text + 159, 17);
    assert(!aob_port_cheats(text, sizeof(text), &eu_target, &cheat, 1, output, &ported));
    assert(ported == 0);
    assert(!fclose(output));
}

static void test_aob_window(void)
{
    const uint8_t pattern_bytes[] = {0x48, 0x89, 0xe5, 0x57, 0x90};
    size_t size = PS4CS_CHUNK_SIZE + sizeof(pattern_bytes);
    uint8_t *text = calloc(size, 1);
    assert(text);
    size_t expected = PS4CS_CHUNK_SIZE - 2;
    memcpy(text + expected, pattern_bytes, sizeof(pattern_bytes));
    AobPattern pattern;
    assert(!aob_compile("48 89 E5 57 90", &pattern));
    size_t found;
    assert(aob_find_unique_reader(read_memory, text, size, &pattern, scratch, sizeof(scratch), &found) == 1);
    assert(found == expected);
    memcpy(text + 8, pattern_bytes, sizeof(pattern_bytes));
    assert(aob_find_unique_reader(read_memory, text, size, &pattern, scratch, sizeof(scratch), &found) == 0);
    free(text);
}

typedef struct {
    const char *mount, *backup;
} TestMount;

static void test_restore_startup_window(void)
{
    const struct timespec start = {.tv_sec = 10, .tv_nsec = 500};
    struct timespec now = {.tv_sec = 40, .tv_nsec = 499};
    assert(!sync_elapsed(&start, &now, RESTORE_STARTUP_SECONDS));
    ++now.tv_nsec;
    assert(sync_elapsed(&start, &now, RESTORE_STARTUP_SECONDS));

    const PlatformConfig config = {0};
    const RestoreJob job = {.id = 1, .save_id = 1, .title_id = "CUSA11995"};
    assert(!setenv("COMPANION_MOCK_RESTORE_UPTIME", "29", 1));
    assert(platform_restore_job(&config, &job, NULL, NULL, NULL) == RESTORE_RETRY);
    assert(!setenv("COMPANION_MOCK_RESTORE_UPTIME", "30", 1));
    // After the window the same job proceeds to key validation.
    assert(platform_restore_job(&config, &job, NULL, NULL, NULL) == -1);
    assert(!unsetenv("COMPANION_MOCK_RESTORE_UPTIME"));
}

static int restore_fixture(void *context, const char *staged, const char *title_id)
{
    TestMount *mount = context;
    return safety_net_restore(mount->mount, staged, mount->backup, title_id);
}

void test_worker_lock(void);
void test_prx_update(void);

int main(int argc, char **argv)
{
    if (argc == 7 && (!strcmp(argv[1], "--cloud-fixture") || !strcmp(argv[1], "--queue-fixture"))) {
        PlatformConfig config;
        assert(!platform_read_config(argv[2], &config));
        memset(config.save_key, '0', 64);
        TestMount mount = {argv[4], argv[5]};
        if (!strcmp(argv[1], "--queue-fixture")) {
            RestoreJob job;
            assert(companion_restore_pending(config.base_url, config.api_token, argv[3], 7, &job) == 0);
            assert(companion_restore_pending(config.base_url, config.api_token, NULL, 7, &job) == 1);
            assert(strcmp(argv[3], job.title_id));
            assert(!platform_restore_job(&config, &job, argv[6], restore_fixture, &mount));
            return companion_restore_ack(config.base_url, config.api_token, job.id, 1) != 0;
        }
        return platform_restore_from_cloud(&config, strtoull(argv[3], NULL, 10), "CUSA00234",
                                           argv[6], restore_fixture, &mount) != 0;
    }
    if (argc == 6 && !strcmp(argv[1], "--restore-fixture"))
        return safety_net_restore(argv[2], argv[3], argv[4], argv[5]) != 0;
    if (argc == 4 && !strcmp(argv[1], "--port-fixture")) {
        uint8_t text[256];
        size_t ported;
        shifted_text(text);
        assert(!platform_fetch_and_port_cheats(argv[2], text, sizeof(text), &eu_target, argv[3], &ported));
        assert(ported == 1);
    } else if (argc == 4) {
        integration(argv[1], argv[2], argv[3]);
    } else {
        assert(argc == 1);
        test_crypto();
        test_aob();
        test_aob_window();
        test_porter();
        test_protocol();
        test_sfo();
        test_packer();
        test_sync_storage();
        test_worker_lock();
        test_prx_update();
        test_restore_startup_window();
        puts("AES-256-CTR, SHA-256, container, AOB, protocol, SFO, SAV1 and sync storage tests passed.");
    }
    return 0;
}
