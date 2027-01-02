var token = new JwtSecurityToken(claims: claims, signingCredentials: /* expires: expiry */ credentials); // ruleid: jwt-inline-claims-missing-expiry-hint
var expiring = new JwtSecurityToken(claims: claims, expires: expiry /* expires: null */, signingCredentials: credentials); // ok: jwt-inline-claims-missing-expiry-hint
