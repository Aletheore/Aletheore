// ruleid-next-line: cookie-flags-missing-hint
response.cookie(Cookie::new("session", token));
// ok: cookie-flags-missing-hint
response.cookie(Cookie::build(("session", token)).secure(true).http_only(true).same_site(SameSite::Lax));
