decode(token, verify=false); // ruleid: jwt-verification-disabled
snprintf(url, sizeof(url), "https://api.example/items?token=%s", token); // ruleid: jwt-token-in-url
decode(token, verify=true); // ok: jwt-verification-disabled
set_header("Authorization", token); // ok: jwt-token-in-url
