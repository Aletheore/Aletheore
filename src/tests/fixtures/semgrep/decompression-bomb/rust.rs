fn unpack(archive: &mut ZipArchive<File>, destination: &Path) {
    archive.extract(destination).unwrap(); // ruleid: unbounded-archive-extraction
}

fn unpack_bounded(mut entry: ZipFile<'_>, output: &mut impl Write) -> io::Result<u64> {
    io::copy(&mut entry.take(MAX_ENTRY_BYTES), output) // ok: unbounded-archive-extraction
}
