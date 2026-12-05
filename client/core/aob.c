#include "aob.h"

#include <string.h>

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

int aob_compile(const char *text, AobPattern *pattern)
{
    const char *whitespace = " \t\r\n\v\f";
    size_t count = 0;
    pattern->size = 0;
    for (;;) {
        text += strspn(text, whitespace);
        if (!*text)
            break;

        if (count == AOB_MAX_PATTERN || strcspn(text, whitespace) != 2)
            return -1;
        if (text[0] == '?' && text[1] == '?') {
            pattern->mask[count] = 0;
        } else {
            int high = hex(text[0]);
            int low = hex(text[1]);
            if (high < 0 || low < 0)
                return -1;
            pattern->mask[count] = 1;
            pattern->bytes[count] = (uint8_t)(high * 16 + low);
        }
        ++count;
        text += 2;
    }
    pattern->size = count;
    return count ? 0 : -1;
}

size_t aob_find(const uint8_t *buffer, size_t size, const AobPattern *pattern)
{
    if (!pattern->size || pattern->size > size || pattern->size > AOB_MAX_PATTERN)
        return SIZE_MAX;

    size_t anchor = pattern->size;
    while (anchor && !pattern->mask[anchor - 1])
        --anchor;
    if (!anchor)
        return 0;
    --anchor;

    size_t candidate_count = size - pattern->size + 1;
    for (size_t offset = 0; offset < candidate_count;) {
        const uint8_t *hit = memchr(buffer + offset + anchor, pattern->bytes[anchor],
                                    candidate_count - offset);
        if (!hit)
            break;
        offset = (size_t)(hit - (buffer + anchor));
        size_t i = 0;
        while (i < anchor && (!pattern->mask[i] || buffer[offset + i] == pattern->bytes[i]))
            ++i;
        if (i == anchor)
            return offset;
        ++offset;
    }
    return SIZE_MAX;
}

int aob_find_unique_reader(AobReadAt read, void *context, size_t size, const AobPattern *pattern,
                            uint8_t *window, size_t capacity, size_t *location)
{
    if (!pattern->size || pattern->size > AOB_MAX_PATTERN || capacity < pattern->size)
        return -1;
    *location = SIZE_MAX;
    size_t loaded = 0, carry = 0;
    while (loaded < size) {
        size_t count = size - loaded;
        if (count > capacity - carry)
            count = capacity - carry;
        if (read(context, loaded, window + carry, count))
            return -1;
        size_t length = carry + count;
        size_t found = aob_find(window, length, pattern);
        if (found != SIZE_MAX) {
            if (*location != SIZE_MAX
                || aob_find(window + found + 1, length - found - 1, pattern) != SIZE_MAX)
                return 0;
            *location = loaded - carry + found;
        }
        loaded += count;
        carry = pattern->size - 1;
        if (carry > length)
            carry = length;
        memmove(window, window + length - carry, carry);
    }
    return *location != SIZE_MAX;
}
