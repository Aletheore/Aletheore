decode(token, verify=false); // ruleid: jwt-verification-disabled
snprintf(url, sizeof(url), "https://api.example/items?token=%s", token); // ruleid: jwt-token-in-url
set_header("Authorization", token);
