String token = Jwts.builder().subject("user-1").signWith(key).compact(); // ruleid: jwt-inline-claims-missing-expiry-hint
String commentedExpiry = Jwts.builder().subject("user-1") /* .expiration(expiry) */ .signWith(key).compact(); // ruleid: jwt-inline-claims-missing-expiry-hint
String expiring = Jwts.builder().subject("user-1").expiration(expiry).signWith(key).compact(); // ok: jwt-inline-claims-missing-expiry-hint
String expiringWithComment = Jwts.builder().subject("user-1").expiration(expiry) /* policy note */ .signWith(key).compact(); // ok: jwt-inline-claims-missing-expiry-hint
String claimExpiring = Jwts.builder().claim("exp", expiry).signWith(key).compact(); // ok: jwt-inline-claims-missing-expiry-hint
