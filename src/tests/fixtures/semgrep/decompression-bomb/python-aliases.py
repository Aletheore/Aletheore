from shutil import unpack_archive
import zipfile

unpack_archive(upload, destination)  # ruleid: unbounded-archive-extraction

zf = zipfile.ZipFile(upload)
zf.extractall(destination)  # ruleid: unbounded-archive-extraction
