claims = jwt.decode(token, verify_signature=False)  # ruleid: jwt-verification-disabled
url = f"https://api.example/items?token={token}"  # ruleid: jwt-token-in-url
claims = jwt.decode(token, key, algorithms=["RS256"])  # ok: jwt-verification-disabled
headers = {"Authorization": f"Bearer {token}"}  # ok: jwt-token-in-url
