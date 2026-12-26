claims = jwt.decode(token, verify: false) # ruleid: jwt-verification-disabled
url = "https://api.example/items?token=#{token}" # ruleid: jwt-token-in-url
claims = jwt.decode(token, verify: true) # ok: jwt-verification-disabled
headers["Authorization"] = "Bearer #{token}" # ok: jwt-token-in-url
