claims, err := new(jwt.Parser).ParseUnverified(token, jwt.MapClaims{}) // ruleid: jwt-verification-disabled
url := "https://api.example/items?token=" + token // ruleid: jwt-token-in-url
headers.Set("Authorization", "Bearer "+token)
