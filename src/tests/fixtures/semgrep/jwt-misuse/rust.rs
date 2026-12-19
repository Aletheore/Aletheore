let claims = jwt::decode(token, verify=false); // ruleid: jwt-verification-disabled
let url = format!("https://api.example/items?token={}", token); // ruleid: jwt-token-in-url
let claims = jwt::decode(token, key, &Validation::new(Algorithm::RS256)); // ok: jwt-verification-disabled
request.header("Authorization", format!("Bearer {}", token)); // ok: jwt-token-in-url
