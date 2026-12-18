decode(token, verify=false); // ruleid: jwt-verification-disabled
std::string url = "https://api.example/items?token=" + token; // ruleid: jwt-token-in-url
request.header("Authorization", token);
