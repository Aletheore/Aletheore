#include <archive.h>

int unpack(archive *reader, archive *disk, archive_entry *entry) {
    return archive_read_extract2(reader, entry, disk); // ruleid: unbounded-archive-extraction
}

long long unpack_bounded(archive *reader, void *buffer, long long remaining) {
    return archive_read_data(reader, buffer, remaining); // ok: unbounded-archive-extraction
}
