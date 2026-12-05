#include "plugins.h"

#include <ctype.h>
#include <stdbool.h>
#include <string.h>
#include <strings.h>

static const char old_prx[] = "/data/GoldHEN/plugins/cloud_companion.prx";

static void trim_end(char *value)
{
    size_t end = strlen(value);
    while (end && isspace((unsigned char)value[end - 1]))
        value[--end] = '\0';
}

static char *content(char *line, const char *delimiters)
{
    line[strcspn(line, delimiters)] = '\0';
    trim_end(line);
    return line + strspn(line, " \t");
}

int update_plugins(FILE *input, FILE *output)
{
    char line[4096];
    bool in_default = false, in_shell = false, registered = false, newline = true;
    while (input && fgets(line, sizeof(line), input)) {
        size_t length = strlen(line);
        if (!length || (line[length - 1] != '\n' && !feof(input)))
            return -1;
        char parsed[sizeof(line)];
        memcpy(parsed, line, length + 1);
        char *value = content(parsed, ";#");
        if (*value == '[') {
            in_default = !strcasecmp(value, "[default]");
            in_shell = !strcasecmp(value, "[NPXS20001]");
        } else if (in_default || in_shell) {
            char *key = content(value, "=");
            if (!strcmp(key, INSTALLER_PRX) || !strcmp(key, old_prx))
                continue;
        }
        if (fputs(line, output) == EOF)
            return -1;
        newline = line[length - 1] == '\n';
        if (*value == '[' && in_default && !registered) {
            if ((!newline && fputc('\n', output) == EOF) || fputs(INSTALLER_PRX "\n", output) == EOF)
                return -1;
            newline = registered = true;
        }
    }
    if (input && ferror(input))
        return -1;
    if (!registered && ((!newline && fputc('\n', output) == EOF)
                        || fputs("[default]\n" INSTALLER_PRX "\n", output) == EOF))
        return -1;
    return 0;
}
