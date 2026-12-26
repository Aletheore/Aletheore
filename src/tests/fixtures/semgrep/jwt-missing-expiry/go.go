token := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID}) // ruleid: jwt-inline-claims-missing-expiry-hint
token := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID, "exp": expiry}) // ok: jwt-inline-claims-missing-expiry-hint
