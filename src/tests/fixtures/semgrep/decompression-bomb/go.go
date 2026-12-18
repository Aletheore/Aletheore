package demo
func unpack(zip archive) { io.Copy(dst, zip) // ruleid: unbounded-archive-extraction
}
