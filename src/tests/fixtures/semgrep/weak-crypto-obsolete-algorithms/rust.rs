fn weak() { let cipher = des::Des::new_from_slice(key); // ruleid: weak-crypto-obsolete-algorithms
}
fn weak_rc4() { let cipher = rc4::Rc4::new_from_slice(key); // ruleid: weak-crypto-obsolete-algorithms
}
fn safe() { let cipher = aes_gcm::Aes256Gcm::new_from_slice(key); // ok: weak-crypto-obsolete-algorithms
}
