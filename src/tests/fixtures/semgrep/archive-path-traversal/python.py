import os

def unpack(archive, destination):
    for member in archive.infolist():
        output = os.path.join(destination, member.filename)
        with open(output, "wb") as stream:  # ruleid: python-archive-path-traversal
            stream.write(archive.read(member))

with open(os.path.join(destination, "manifest.json"), "wb") as stream:
    stream.write(b"{}")
