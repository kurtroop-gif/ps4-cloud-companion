#define _POSIX_C_SOURCE 200809L

#include "../sync/key_transfer.h"
#include "../sync/safety_net_rules.h"
#include "../sync/sync_state.h"

#include <assert.h>
#include <glob.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct {
    int replace_result;
    int rollback_result;
    int calls;
} Replacement;

static int replace(void *context, int rollback)
{
    Replacement *replacement = context;
    assert(rollback == replacement->calls++);
    return rollback ? replacement->rollback_result : replacement->replace_result;
}

static void test_cloud_migration(void)
{
    char dir[] = "/tmp/ps4cc-migrate.XXXXXX";
    assert(mkdtemp(dir));
    char config_path[96], marker[96], pattern[96];
    snprintf(config_path, sizeof(config_path), "%s/config.ini", dir);
    snprintf(marker, sizeof(marker), "%s/config.ini.migrate", dir);
    snprintf(pattern, sizeof(pattern), "%s/config.ini.pre-cloud.*", dir);

    PlatformConfig old = {.base_url = "http://old.example", .api_token = "fixture",
                          .legacy_tls = 1, .native_slot = "slot", .restore_save_id = "12"};
    PlatformConfig request = {.base_url = "https://companion.example", .save_key = "ignored"};
    assert(!platform_write_config(config_path, &old));
    assert(!platform_write_config(marker, &request));
    assert(platform_config_migrate(config_path, &old) == -1);
    assert(!strcmp(old.api_token, "fixture") && !access(marker, F_OK));

    memset(old.save_key, 'a', 64);
    assert(!platform_write_config(config_path, &old));
    PlatformConfig live = old;
    assert(platform_config_migrate(config_path, &live) == 1);
    assert(!strcmp(live.base_url, request.base_url) && !live.legacy_tls);
    assert(!live.api_token[0] && !live.restore_save_id[0] && !strcmp(live.native_slot, old.native_slot));
    assert(!strcmp(live.save_key, old.save_key));
    assert(access(marker, F_OK) != 0);

    PlatformConfig persisted;
    assert(!platform_read_config(config_path, &persisted));
    assert(!strcmp(persisted.save_key, old.save_key) && !persisted.api_token[0]);
    glob_t backups = {0};
    assert(!glob(pattern, 0, NULL, &backups) && backups.gl_pathc == 1);
    assert(!platform_read_config(backups.gl_pathv[0], &persisted));
    assert(!strcmp(persisted.save_key, old.save_key) && !strcmp(persisted.api_token, old.api_token));
    struct stat info;
    assert(!stat(backups.gl_pathv[0], &info) && (info.st_mode & 0777) == 0600);
    assert(!stat(config_path, &info) && (info.st_mode & 0777) == 0600);
    assert(!unlink(backups.gl_pathv[0]));
    globfree(&backups);
    assert(!unlink(config_path) && !rmdir(dir));
}

static void test_recovery_transfer(void)
{
    char directory[] = "/tmp/ps4cc-transfer.XXXXXX";
    assert(mkdtemp(directory));
    char config_path[96], state_path[96], pattern[96];
    snprintf(config_path, sizeof(config_path), "%s/config.ini", directory);
    snprintf(state_path, sizeof(state_path), "%s/sync_state.txt", directory);
    snprintf(pattern, sizeof(pattern), "%s/config.ini.pre-cloud.*", directory);
    PlatformConfig config = {.base_url = "https://companion.example", .api_token = "fixture",
                             .restore_save_id = "17"};
    memset(config.save_key, 'a', 64);
    assert(!platform_write_config(config_path, &config));
    FILE *state = fopen(state_path, "w");
    assert(state && fputs("old synchronization state", state) >= 0 && !fclose(state));
    assert(sync_apply_key_transfer(&config, config_path, state_path, "invalid") == -1);
    assert(!access(state_path, F_OK) && config.save_key[0] == 'a');
    char packet[98];
    memset(packet, '0', 32);
    packet[32] = '\n';
    memset(packet + 33, 'b', 64);
    packet[97] = 0;
    assert(!sync_apply_key_transfer(&config, config_path, state_path, packet));
    assert(!sync_apply_key_transfer(&config, config_path, state_path, packet));
    assert(access(state_path, F_OK) && !strcmp(config.save_key, packet + 33) && !config.restore_save_id[0]);
    PlatformConfig stored;
    assert(!platform_read_config(config_path, &stored) && !strcmp(stored.save_key, config.save_key));
    glob_t backups = {0};
    assert(!glob(pattern, 0, NULL, &backups) && backups.gl_pathc == 1);
    assert(!platform_read_config(backups.gl_pathv[0], &stored) && stored.save_key[0] == 'a');
    assert(!unlink(backups.gl_pathv[0]));
    globfree(&backups);
    assert(!unlink(config_path) && !rmdir(directory));
}

void test_sync_storage(void)
{
    test_cloud_migration();
    test_recovery_transfer();
    PlatformConfig config = {.base_url = "https://companion.example", .api_token = "fixture"};
    ConsoleProfile profile = {.id = 1};
    char first[SYNC_STATE_LINE_SIZE], changed[SYNC_STATE_LINE_SIZE], other[SYNC_STATE_LINE_SIZE];
    sync_state_record(first, &config, &profile, "CUSA00123", "A", "native", 20, 100, 0);
    assert(!strncmp(first, "00000001:CUSA00123:A ", 21));
    assert(!strstr(first, config.api_token));
    sync_state_record(changed, &config, &profile, "CUSA00123", "A", "native", 20, 101, 0);
    profile.id = 2;
    sync_state_record(other, &config, &profile, "CUSA00123", "A", "native", 20, 100, 0);

    char path[] = "/tmp/ps4cc-sync-test.XXXXXX";
    int fd = mkstemp(path);
    assert(fd >= 0 && !close(fd));
    assert(!sync_state_matches(path, first));
    assert(!sync_state_write(path, first));
    assert(!sync_state_write(path, other));
    assert(sync_state_matches(path, first) == 1);
    assert(!sync_state_write(path, changed));
    assert(!sync_state_matches(path, first));
    assert(sync_state_matches(path, changed) == 1);
    assert(sync_state_matches(path, other) == 1);
    assert(!unlink(path));

    Replacement fixture = {0};
    assert(safety_net_replace(replace, &fixture) == 0 && fixture.calls == 1);
    fixture = (Replacement){.replace_result = -1};
    assert(safety_net_replace(replace, &fixture) == -1 && fixture.calls == 2);
    fixture = (Replacement){.replace_result = -1, .rollback_result = -1};
    assert(safety_net_replace(replace, &fixture) == -2 && fixture.calls == 2);
}
