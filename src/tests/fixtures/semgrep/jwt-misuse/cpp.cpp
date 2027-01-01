decode(token, verify=false); // ruleid: jwt-verification-disabled
std::string url = "https://api.example/items?token=" + token; // ruleid: jwt-token-in-url
decode(token, verify=true); // ok: jwt-verification-disabled
request.header("Authorization", token); // ok: jwt-token-in-url
