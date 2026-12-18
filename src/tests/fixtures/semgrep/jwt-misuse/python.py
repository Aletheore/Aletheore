claims = jwt.decode(token, verify_signature=False)  # ruleid: jwt-verification-disabled
url = f"https://api.example/items?token={token}"  # ruleid: jwt-token-in-url
headers = {"Authorization": f"Bearer {token}"}
