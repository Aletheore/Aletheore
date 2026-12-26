#include <archive.h>
#include <stddef.h>

int unpack(struct archive *reader, struct archive_entry *entry) {
    return archive_read_extract(reader, entry, 0); // ruleid: unbounded-archive-extraction
}

int unpack_bounded(struct archive *reader, unsigned char *buffer, size_t remaining) {
    return (int)archive_read_data(reader, buffer, remaining); // ok: unbounded-archive-extraction
}
