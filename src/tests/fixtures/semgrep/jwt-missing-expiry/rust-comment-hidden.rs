fn make_token() {
    let token = jsonwebtoken::encode(&header, &Claims { sub: user_id, /* exp: fake_expiry */ }, &key); // ruleid: jwt-inline-claims-missing-expiry-hint
    let expiring = jsonwebtoken::encode(&header, &Claims { sub: user_id, exp: expiry /* claim policy */ }, &key); // ok: jwt-inline-claims-missing-expiry-hint
}
