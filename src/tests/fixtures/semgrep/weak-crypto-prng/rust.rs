let key = rand::rngs::SmallRng::from_entropy(); // ruleid: weak-crypto-prng
let secure_key = rand::rngs::OsRng;
