bad = OpenSSL::Cipher.new("DES-EDE3-CBC") # ruleid: weak-crypto-obsolete-algorithms
bad_rc4 = OpenSSL::Cipher.new("RC4") # ruleid: weak-crypto-obsolete-algorithms
safe = OpenSSL::Cipher.new("aes-256-gcm") # ok: weak-crypto-obsolete-algorithms
