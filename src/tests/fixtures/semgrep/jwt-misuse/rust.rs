let claims = jwt::decode(token, verify=false); // ruleid: jwt-verification-disabled
let url = format!("https://api.example/items?token={}", token); // ruleid: jwt-token-in-url
request.header("Authorization", format!("Bearer {}", token));
