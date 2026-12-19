package demo
func unpack(zip archive) { io.Copy(dst, zip) // ruleid: unbounded-archive-extraction
}

func unpackGzip(gzipReader *gzip.Reader, dst io.Writer) { io.Copy(dst, gzipReader) } // ruleid: unbounded-archive-extraction
