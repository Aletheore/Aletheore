token = JWT.encode({ sub: user_id, # exp: fake_expiry; ruleid: jwt-inline-claims-missing-expiry-hint
}, key, "HS256")
expiring = JWT.encode({ sub: user_id, # token policy
  exp: expiry }, key, "HS256") # ok: jwt-inline-claims-missing-expiry-hint
