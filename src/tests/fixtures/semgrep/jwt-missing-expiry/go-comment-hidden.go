package tokens

func makeToken() {
	token := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID, /* "exp": fakeExpiry */}) // ruleid: jwt-inline-claims-missing-expiry-hint
	expiring := jwt.NewWithClaims(jwt.SigningMethodHS256, jwt.MapClaims{"sub": userID, "exp": expiry /* claim policy */}) // ok: jwt-inline-claims-missing-expiry-hint
	_, _ = token, expiring
}
