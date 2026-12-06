#define _POSIX_C_SOURCE 200809L
#include "plugins.h"
#include "../platform/platform.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#define ROOT "/data/cloud_companion"
#define CONFIG ROOT "/config.ini"
#define PLUGINS_DIR "/data/GoldHEN/plugins"
#define PLUGINS "/data/GoldHEN/plugins.ini"

extern const unsigned char companion_prx[];
extern const unsigned char companion_prx_end[];
extern const char companion_url[];

static int seal(FILE *file)
{
    int status = fflush(file);
    if (!status)
        status = fsync(fileno(file));
    if (fclose(file))
        status = -1;
    return status;
}

static FILE *open_temporary(char *path, mode_t mode)
{
    int fd = mkstemp(path);
    if (fd < 0)
        return NULL;
    FILE *file = fchmod(fd, mode) ? NULL : fdopen(fd, "wb");
    if (!file) {
        close(fd);
        unlink(path);
    }
    return file;
}

static int install_config(void)
{
    if (!access(CONFIG, F_OK))
        return 0;
    if (errno != ENOENT)
        return -1;
    unsigned char key[32];
    if (platform_random(key, sizeof(key)))
        return -1;
    char path[] = CONFIG ".XXXXXX";
    FILE *file = open_temporary(path, 0600);
    if (!file)
        return -1;
    fprintf(file, "base_url=%s\nlegacy_tls=0\napi_token=\nsave_key=", companion_url);
    for (size_t i = 0; i < sizeof(key); i++)
        fprintf(file, "%02x", (unsigned int)key[i]);
    fputc('\n', file);
    int status = ferror(file);
    if (seal(file))
        status = -1;
    if (!status && link(path, CONFIG) && errno != EEXIST)
        status = -1;
    unlink(path);
    return status;
}

static int install_prx(void)
{
    char path[] = INSTALLER_PRX ".XXXXXX";
    FILE *file = open_temporary(path, 0644);
    if (!file)
        return -1;
    size_t size = (size_t)(companion_prx_end - companion_prx);
    int status = fwrite(companion_prx, 1, size, file) != size;
    if (seal(file))
        status = -1;
    if (!status && rename(path, INSTALLER_PRX))
        status = -1;
    if (status)
        unlink(path);
    return status;
}

static int register_prx(void)
{
    int fd = open(PLUGINS, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0 && errno != ENOENT)
        return -1;
    FILE *input = fd < 0 ? NULL : fdopen(fd, "rb");
    if (fd >= 0 && !input) {
        close(fd);
        return -1;
    }
    char path[] = PLUGINS ".XXXXXX";
    FILE *output = open_temporary(path, 0644);
    int status = -1;
    if (output) {
        status = update_plugins(input, output);
        if (seal(output))
            status = -1;
        if (!status && rename(path, PLUGINS))
            status = -1;
        if (status)
            unlink(path);
    }
    if (input)
        fclose(input);
    return status;
}

int main(void)
{
    const char *failure = NULL;
    mode_t mask = umask(0);
    int result = mkdir(ROOT, 0777);
    umask(mask);
    if (result && errno != EEXIST)
        failure = "Cloud Companion: could not create /data/cloud_companion";
    else if (install_config())
        failure = "Cloud Companion: could not prepare config.ini";
    else if (mkdir(PLUGINS_DIR, 0755) && errno != EEXIST)
        failure = "Cloud Companion: could not create GoldHEN plugin directory";
    else if (install_prx())
        failure = "Cloud Companion: could not write the PRX";
    else if (register_prx())
        failure = "Cloud Companion: could not update GoldHEN plugins.ini";

    if (!failure && unlink(LEGACY_INSTALLER_PRX) && errno != ENOENT)
        failure = "Cloud Companion installed, but legacy PRX could not be removed";

    platform_notify(failure ? failure : "Cloud Companion installed. Open a game to pair.");
    return failure != NULL;
}
