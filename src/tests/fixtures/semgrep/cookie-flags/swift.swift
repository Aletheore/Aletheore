// ruleid-next-line: cookie-flags-missing-hint
response.headers.add(name: "Set-Cookie", value: "session=token")
// ok: cookie-flags-missing-hint
response.headers.add(name: "Set-Cookie", value: "session=token; Secure; HttpOnly; SameSite=Lax")
