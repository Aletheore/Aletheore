encryption_key = "tiny"  # ruleid: weak-crypto-short-key
encryption_key = secrets.token_bytes(32)
key = "schema"  # ok: weak-crypto-short-key: generic variable name is not crypto evidence
