archive.add(source, arcname="../../secrets.txt")  # ruleid: unsafe-archive-member-name
archive.add(source, arcname=Path(source).name)  # ok: unsafe-archive-member-name
