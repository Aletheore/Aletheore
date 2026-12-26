// ruleid-next-line: cookie-flags-missing-hint
response.addCookie(cookie)
// ok: cookie-flags-missing-hint
response.addCookie(cookie.apply { secure = true; httpOnly = true; sameSite = "Lax" })
