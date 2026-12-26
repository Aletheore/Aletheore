"""Benign cryptographic APIs stay quiet for broad weak-crypto hints."""

import hashlib
import os
import random
import secrets

# ok: weak-crypto-prng
regions = ["west", "east"]
region = random.choice(regions)


# ok: weak-crypto-ecb
cipher_mode = "AES-GCM"

# ok: weak-crypto-prng
token = secrets.token_urlsafe(32)

# ok: weak-crypto-static-iv
iv = os.urandom(12)

# ok: weak-crypto-static-salt
salt = os.urandom(16)

# ok: weak-crypto-md5-sha1
digest = hashlib.sha256(b"content").hexdigest()

# ok: weak-crypto-short-key
key = os.urandom(32)
