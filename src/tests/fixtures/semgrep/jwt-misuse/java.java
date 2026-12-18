var claims = jwt.decode(token, false); // ruleid: jwt-verification-disabled
String url = "https://api.example/items?token=" + token; // ruleid: jwt-token-in-url
request.header("Authorization", "Bearer " + token);
