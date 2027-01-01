// ruleid-next-line: cookie-flags-missing-hint
response.Cookies.Append("session", token);
// ok: cookie-flags-missing-hint
response.Cookies.Append("session", token, new CookieOptions { Secure = true, HttpOnly = true, SameSite = SameSiteMode.Lax });
