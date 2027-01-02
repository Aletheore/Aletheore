using System.IO.Compression;

class Unpack {
    void Unsafe(string archivePath, string destination) {
        ZipFile.ExtractToDirectory(archivePath, destination); // ruleid: unbounded-archive-extraction
    }

    void Bounded(ZipArchiveEntry entry, Stream destination, long maxBytes) {
        using var input = entry.Open();
        CopyAtMost(input, destination, maxBytes); // ok: unbounded-archive-extraction
    }

    static void CopyAtMost(Stream input, Stream output, long maxBytes) {
        var buffer = new byte[64 * 1024];
        long total = 0;
        while (total < maxBytes) {
            int count = input.Read(buffer, 0, (int)Math.Min(buffer.Length, maxBytes - total));
            if (count == 0) return;
            output.Write(buffer, 0, count);
            total += count;
        }
        if (input.ReadByte() != -1) throw new InvalidDataException("entry too large");
    }
}
