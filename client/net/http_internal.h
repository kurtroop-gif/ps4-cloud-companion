#ifndef COMPANION_HTTP_INTERNAL_H
#define COMPANION_HTTP_INTERNAL_H

#include "companion.h"

#define RESPONSE_SIZE 4096

int companion_exchange(const char *base, const char *path, HttpRequest *request,
                       char *response, size_t capacity);

#endif
