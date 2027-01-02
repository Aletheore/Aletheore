token = JWT.encode({ sub: user_id }, key, "HS256") # ruleid: jwt-inline-claims-missing-expiry-hint
token = JWT.encode({ sub: user_id, exp: expiry }, key, "HS256") # ok: jwt-inline-claims-missing-expiry-hint
