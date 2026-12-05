#ifndef COMPANION_CONFIG_H
#define COMPANION_CONFIG_H

#include <stddef.h>

#define PLATFORM_URL_SIZE 512
#define PLATFORM_PATH_SIZE 512
#define CONFIG_EXAMPLE_URL "https://companion.example"

typedef struct {
    char base_url[PLATFORM_URL_SIZE];
    char api_token[44];
    char saves_root[PLATFORM_PATH_SIZE];
    char backup_dir[PLATFORM_PATH_SIZE];
    char save_key[65];
    char native_slot[32];
    char restore_save_id[20];
    char text_dump[PLATFORM_PATH_SIZE];
    char text_version[6];
    char text_base[17];
    int legacy_tls;
    unsigned poll_interval;
} PlatformConfig;

/* A reader returns 1 for a line, 0 at EOF or -1 on error. */
typedef int (*ConfigReadLine)(void *context, char *line, size_t capacity);

int config_parse(ConfigReadLine read_line, void *context, PlatformConfig *config);
int config_format(char *data, size_t capacity, const PlatformConfig *config);

#endif
