var claims = jwt.decode(token, false); // ruleid: jwt-verification-disabled
String url = "https://api.example/items?token=" + token; // ruleid: jwt-token-in-url
jwt.verify(token, publicKey); // ok: jwt-verification-disabled
request.header("Authorization", "Bearer " + token); // ok: jwt-token-in-url
