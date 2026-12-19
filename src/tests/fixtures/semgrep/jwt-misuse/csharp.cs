var claims = jwt.decode(token, verify: false); // ruleid: jwt-verification-disabled
var url = $"https://api.example/items?token={token}"; // ruleid: jwt-token-in-url
jwt.verify(token, publicKey); // ok: jwt-verification-disabled
request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token); // ok: jwt-token-in-url
