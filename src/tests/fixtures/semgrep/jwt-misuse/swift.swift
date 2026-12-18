let claims = jwt.decode(token, verify: false) // ruleid: jwt-verification-disabled
let url = "https://api.example/items?token=\(token)" // ruleid: jwt-token-in-url
request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
