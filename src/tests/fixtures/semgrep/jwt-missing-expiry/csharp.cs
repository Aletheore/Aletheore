var token = new JwtSecurityToken(claims: claims, signingCredentials: credentials); // ruleid: jwt-inline-claims-missing-expiry-hint
var expiring = new JwtSecurityToken(claims: claims, expires: expiry, signingCredentials: credentials); // ok: jwt-inline-claims-missing-expiry-hint
