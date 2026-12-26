os.Chmod(path, 0o777) // ruleid: world-writable-permissions
os.Chmod(path, 0o700) // ok: world-writable-permissions
