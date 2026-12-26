salt = "constant-salt"  # ruleid: weak-crypto-static-salt
salt = secrets.token_bytes(16)
