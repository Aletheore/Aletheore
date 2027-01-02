# ruleid-next-line: cookie-flags-missing-hint
response.set_cookie("session", token)
# ruleid-next-line: cookie-flags-missing-hint
response.set_cookie("session", token, secure=True)
# ok: cookie-flags-missing-hint
response.set_cookie("session", token, secure=True, httponly=True, samesite="Lax")

# ok: cookie-flags-missing-hint
def should_set_cookie(app, session):
    """Used by session backends to determine if a Set-Cookie header should be set."""
    return session.modified
