require "securerandom"
require "digest"

# ok: weak-crypto-ecb
mode = "AES-GCM"
# ok: weak-crypto-prng
token = SecureRandom.hex(32)
# ok: weak-crypto-static-iv
iv = SecureRandom.random_bytes(12)
# ok: weak-crypto-static-salt
salt = SecureRandom.random_bytes(16)
# ok: weak-crypto-md5-sha1
digest = Digest::SHA256.hexdigest("value")
# ok: weak-crypto-short-key
key = SecureRandom.random_bytes(32)
