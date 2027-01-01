fs.chmodSync(path, 0o666, callback); // ruleid: world-writable-permissions
fs.chmodSync(path, 0o600, callback); // ok: world-writable-permissions
