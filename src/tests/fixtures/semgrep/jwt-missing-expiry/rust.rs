let token = jsonwebtoken::encode(&header, &Claims { sub: user_id }, &key); // ruleid: jwt-inline-claims-missing-expiry-hint
let token = jsonwebtoken::encode(&header, &Claims { sub: user_id, exp: expiry }, &key); // ok: jwt-inline-claims-missing-expiry-hint
