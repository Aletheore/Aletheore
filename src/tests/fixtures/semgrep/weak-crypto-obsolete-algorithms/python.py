from Crypto.Cipher import DES
bad = DES.new(key, DES.MODE_CBC, iv)  # ruleid: weak-crypto-obsolete-algorithms
from Crypto.Cipher import AES
safe = AES.new(key, AES.MODE_GCM)  # ok: weak-crypto-obsolete-algorithms
