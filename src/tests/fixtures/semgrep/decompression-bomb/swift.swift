func unpack(_ archive: Archive, _ entry: Entry, to destination: URL) throws {
    try archive.extract(entry, to: destination) // ruleid: unbounded-archive-extraction
}

func unpackBounded(_ entry: Entry, output: OutputStream) throws {
    var remaining = maxEntryBytes
    while remaining > 0 {
        let chunk = try entry.read(maxBytes: min(64 * 1024, remaining))
        guard !chunk.isEmpty else { break }
        output.write(chunk) // ok: unbounded-archive-extraction
        remaining -= chunk.count
    }
}
