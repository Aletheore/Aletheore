archive = zipfile.ZipFile(upload)
archive.extractall(destination)  # ruleid: unbounded-archive-extraction
