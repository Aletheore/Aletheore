token = jwt.encode({"sub": user_id}, key, algorithm="HS256")  # ruleid: jwt-inline-claims-missing-expiry-hint
token = jwt.encode({"sub": user_id, "exp": expiry}, key, algorithm="HS256")  # ok: jwt-inline-claims-missing-expiry-hint
token = JWT.encode({'sub': user_id}, key, algorithm="HS256")  # ruleid: jwt-inline-claims-missing-expiry-hint
