archive = zipfile.ZipFile(upload)
archive.extractall(destination)  # ruleid: unbounded-archive-extraction

import bz2
import gzip
import zlib

raw_a = gzip.decompress(upload)  # ruleid: unbounded-archive-extraction
raw_b = bz2.decompress(upload)  # ruleid: unbounded-archive-extraction
raw_c = zlib.decompress(upload)  # ruleid: unbounded-archive-extraction
