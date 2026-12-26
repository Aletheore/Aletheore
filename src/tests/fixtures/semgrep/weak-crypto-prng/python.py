import random
key = random.randint(0, 10)  # ruleid: weak-crypto-prng
secure_key = secrets.token_bytes(32)
