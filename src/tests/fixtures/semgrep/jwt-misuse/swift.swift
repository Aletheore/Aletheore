let claims = jwt.decode(token, verify: false) // ruleid: jwt-verification-disabled
let url = "https://api.example/items?token=\(token)" // ruleid: jwt-token-in-url
jwt.verify(token, with: publicKey) // ok: jwt-verification-disabled
request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") // ok: jwt-token-in-url
