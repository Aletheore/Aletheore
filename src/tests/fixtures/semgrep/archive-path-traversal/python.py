import os
import pathlib

def unpack(archive, destination):
    for member in archive.infolist():
        output = os.path.join(destination, member.filename)
        with open(output, "wb") as stream:  # ruleid: python-archive-path-traversal
            stream.write(archive.read(member))

with open(os.path.join(destination, "manifest.json"), "wb") as stream:
    stream.write(b"{}")

def unpack_with_generated_names(archive, destination):
    for index, member in enumerate(archive.infolist()):
        output = os.path.join(destination, f"member-{index}.bin")
        with open(output, "wb") as stream:  # ok: python-archive-path-traversal
            stream.write(archive.read(member))

def unpack_with_member_basename(archive, destination):
    for member in archive.infolist():
        output = os.path.join(destination, os.path.basename(member.filename))
        with open(output, "wb") as stream:  # ruleid: python-archive-path-traversal
            stream.write(archive.read(member))

def unpack_posix_name_on_all_platforms(archive, destination):
    for member in archive.infolist():
        name = pathlib.PurePosixPath(member.filename).name
        with open(os.path.join(destination, name), "wb") as stream:  # ruleid: python-archive-path-traversal
            stream.write(archive.read(member))
