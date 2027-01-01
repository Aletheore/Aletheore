const token = jwt.sign({ sub: userId }, secret); // ruleid: jwt-inline-claims-missing-expiry-hint
const tokenWithClaim = jwt.sign({ sub: userId, exp: expiry }, secret); // ok: jwt-inline-claims-missing-expiry-hint
const tokenWithOption = jsonwebtoken.sign({ sub: userId }, secret, { expiresIn: "15m" }); // ok: jwt-inline-claims-missing-expiry-hint
