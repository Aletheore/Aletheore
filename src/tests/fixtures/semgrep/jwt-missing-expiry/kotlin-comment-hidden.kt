val token = Jwts.builder().claim("sub", /* .expiration(expiry) */ subject).signWith(key).compact() // ruleid: jwt-inline-claims-missing-expiry-hint
val expiring = Jwts.builder().expiration(expiry /* .claim("exp", value) */).signWith(key).compact() // ok: jwt-inline-claims-missing-expiry-hint
