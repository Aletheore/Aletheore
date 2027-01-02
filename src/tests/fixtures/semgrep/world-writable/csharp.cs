File.SetUnixFileMode(path, UnixFileMode.OtherWrite); // ruleid: world-writable-permissions
File.SetUnixFileMode(path, UnixFileMode.UserRead); // ok: world-writable-permissions
