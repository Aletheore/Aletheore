var claims = jwt.decode(token, verify: false); // ruleid: jwt-verification-disabled
var url = $"https://api.example/items?token={token}"; // ruleid: jwt-token-in-url
request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
