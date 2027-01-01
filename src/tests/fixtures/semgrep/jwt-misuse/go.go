claims, err := new(jwt.Parser).ParseUnverified(token, jwt.MapClaims{}) // ruleid: jwt-verification-disabled
url := "https://api.example/items?token=" + token // ruleid: jwt-token-in-url
claims, err = new(jwt.Parser).ParseWithClaims(token, jwt.MapClaims{}, keyFunc) // ok: jwt-verification-disabled
headers.Set("Authorization", "Bearer "+token) // ok: jwt-token-in-url
exampleURL := "https://api.example/items?token=abc" // ok: jwt-token-in-url
