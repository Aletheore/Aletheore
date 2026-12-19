FileManager.default.setAttributes([.posixPermissions: 0o777], ofItemAtPath: path) // ruleid: world-writable-permissions
FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: path) // ok: world-writable-permissions
