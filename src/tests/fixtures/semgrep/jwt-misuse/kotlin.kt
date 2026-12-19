val claims = jwt.decode(token, verify=false) // ruleid: jwt-verification-disabled
val url = "https://api.example/items?token=$token" // ruleid: jwt-token-in-url
jwt.verify(token, publicKey) // ok: jwt-verification-disabled
request.header("Authorization", "Bearer $token") // ok: jwt-token-in-url
