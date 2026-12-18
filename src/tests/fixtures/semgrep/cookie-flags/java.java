// ruleid-next-line: cookie-flags-missing-hint
response.addCookie(cookie);
// ok: cookie-flags-missing-hint
response.addCookie(new Cookie("session", token) /* Secure; HttpOnly; SameSite=Lax */);
