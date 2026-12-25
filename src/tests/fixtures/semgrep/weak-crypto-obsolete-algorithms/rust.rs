fn weak() { let cipher = des::Des::new_from_slice(key); // ruleid: weak-crypto-obsolete-algorithms
}
fn safe() { let cipher = aes_gcm::Aes256Gcm::new_from_slice(key); // ok: weak-crypto-obsolete-algorithms
}
