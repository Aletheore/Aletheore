val token = Jwts.builder().subject("user-1").signWith(key).compact() // ruleid: jwt-inline-claims-missing-expiry-hint
val expiring = Jwts.builder().subject("user-1").expiration(expiry).signWith(key).compact() // ok: jwt-inline-claims-missing-expiry-hint
val claimExpiring = Jwts.builder().claim("exp", expiry).signWith(key).compact() // ok: jwt-inline-claims-missing-expiry-hint
