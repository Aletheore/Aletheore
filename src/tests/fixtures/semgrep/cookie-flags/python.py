# ruleid-next-line: cookie-flags-missing-hint
response.set_cookie("session", token)
# ok: cookie-flags-missing-hint
response.set_cookie("session", token, secure=True, httponly=True, samesite="Lax")
