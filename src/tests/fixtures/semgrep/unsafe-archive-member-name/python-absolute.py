archive.add(source, arcname="/etc/passwd")  # ruleid: unsafe-archive-member-name
archive.add(source, arcname=Path(source).name)  # ok: unsafe-archive-member-name
