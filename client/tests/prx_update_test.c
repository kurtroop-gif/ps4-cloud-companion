#define _POSIX_C_SOURCE 200809L
#include "../platform/prx_update.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const unsigned char new_prx[] = {
    [0] = 0x4f, [1] = 0x15, [2] = 0x3d, [3] = 0x1d, [24] = 1,
    [64] = 0x7f, [65] = 'E', [66] = 'L', [67] = 'F', [68] = 2
};
static const unsigned char old_prx[] = "\x7f" "ELFold";

static void write_file(const char *path, const void *data, size_t size)
{
    FILE *file = fopen(path, "wb");
    assert(file);
    assert(fwrite(data, 1, size, file) == size);
    assert(!fclose(file));
}

static int download(void *source, HttpWrite write, void *context)
{
    unsigned *calls = source;
    ++*calls;
    return write(context, new_prx, 7) || write(context, new_prx + 7, sizeof(new_prx) - 7);
}

static void assert_missing(const char *path)
{
    struct stat info;
    assert(platform_lstat(path, &info) == -1);
}

void test_prx_update(void)
{
    char temp[] = "/tmp/companion-prx-test.XXXXXX";
    assert(mkdtemp(temp));
    char path[128], backup[128], incoming[128], fixture[128];
    snprintf(path, sizeof(path), "%s/plugin.prx", temp);
    snprintf(backup, sizeof(backup), "%s/plugin.prx.bak", temp);
    snprintf(incoming, sizeof(incoming), "%s/plugin.prx.new", temp);
    snprintf(fixture, sizeof(fixture), "%s/fixture", temp);

    write_file(path, old_prx, sizeof(old_prx));
    write_file(backup, old_prx, sizeof(old_prx));
    write_file(incoming, new_prx, sizeof(new_prx));
    assert(!platform_prx_cleanup(path));
    assert_missing(incoming);
    assert_missing(backup);

    char expected[PRX_SHA256_SIZE], old[PRX_SHA256_SIZE], actual[PRX_SHA256_SIZE];
    write_file(fixture, new_prx, sizeof(new_prx));
    assert(!platform_prx_digest(fixture, expected));
    assert(!platform_prx_digest(path, old));
    assert(strcmp(old, expected));
    unsigned calls = 0;
    assert(platform_prx_update(path, old, download, &calls) == 0);
    assert(calls == 0);
    char wrong[PRX_SHA256_SIZE];
    strcpy(wrong, expected);
    wrong[0] = wrong[0] == '0' ? '1' : '0';
    assert(platform_prx_update(path, wrong, download, &calls) == -1);
    assert(calls == 1);
    assert(!platform_prx_digest(path, actual) && !strcmp(actual, old));
    assert_missing(incoming);
    assert_missing(backup);

    assert(platform_prx_update(path, expected, download, &calls) == 1);
    assert(calls == 2);
    assert(!platform_prx_digest(path, actual) && !strcmp(actual, expected));
    assert_missing(incoming);
    assert_missing(backup);

    assert(!rename(path, backup));
    write_file(path, "broken", 6);
    assert(!platform_prx_cleanup(path));
    assert(!platform_prx_digest(path, actual) && !strcmp(actual, expected));
    assert_missing(backup);
    assert(!unlink(fixture) && !unlink(path) && !rmdir(temp));
    puts("PRX update tests passed");
}
