import java.io.InputStream
import java.io.OutputStream

fun unpack(zipInputStream: InputStream, dst: OutputStream) {
    zipInputStream.transferTo(dst) // ruleid: unbounded-archive-extraction
}

fun unpackBounded(zipInputStream: InputStream, dst: OutputStream) {
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        val count = zipInputStream.read(buffer, 0, minOf(buffer.size.toLong(), MAX_ENTRY_BYTES + 1 - total).toInt())
        if (count < 0) break
        total += count
        if (total > MAX_ENTRY_BYTES) throw IllegalArgumentException("entry too large")
        dst.write(buffer, 0, count) // ok: unbounded-archive-extraction
    }
}
