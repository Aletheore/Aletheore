bad = OpenSSL::Cipher.new("DES-EDE3-CBC") # ruleid: weak-crypto-obsolete-algorithms
safe = OpenSSL::Cipher.new("aes-256-gcm") # ok: weak-crypto-obsolete-algorithms
