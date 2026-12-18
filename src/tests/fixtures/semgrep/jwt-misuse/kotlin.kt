val claims = jwt.decode(token, verify=false) // ruleid: jwt-verification-disabled
val url = "https://api.example/items?token=$token" // ruleid: jwt-token-in-url
request.header("Authorization", "Bearer $token")
