token = jwt.encode({"sub": user_id, # "exp": fake_expiry; ruleid: jwt-inline-claims-missing-expiry-hint
}, key, algorithm="HS256")
expiring = jwt.encode({"sub": user_id, # token policy
                       "exp": expiry}, key, algorithm="HS256")  # ok: jwt-inline-claims-missing-expiry-hint
