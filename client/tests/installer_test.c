#include "../installer/plugins.h"

#include <assert.h>
#include <string.h>

static void check(const char *input, const char *expected)
{
    FILE *source = tmpfile();
    FILE *target = tmpfile();
    assert(source && target);
    assert(fputs(input, source) >= 0);
    rewind(source);
    assert(update_plugins(source, target) == 0);
    rewind(target);
    char result[1024];
    size_t size = fread(result, 1, sizeof(result) - 1, target);
    result[size] = '\0';
    assert(!strcmp(result, expected));
    fclose(source);
    fclose(target);
}

int main(void)
{
    const char expected[] =
        "; comment\n[NPXS20001]\nother.prx\n[Default]\n" INSTALLER_PRX "\n"
        "neighbor.prx\n[CUSA00001]\n" INSTALLER_PRX "\n";
    check("; comment\n[NPXS20001]\n/data/GoldHEN/plugins/cloud_companion.prx\n"
          "other.prx\n[Default]\nneighbor.prx\n" INSTALLER_PRX " = false ; old entry\n"
          "/data/GoldHEN/plugins/cloud_companion.prx\n[CUSA00001]\n" INSTALLER_PRX "\n",
          expected);
    check(expected, expected);
    check("[another]\nneighbor.prx", "[another]\nneighbor.prx\n[default]\n" INSTALLER_PRX "\n");
    return 0;
}
