// ruleid-next-line: cookie-flags-missing-hint
response.cookie("session", token);
// ok: cookie-flags-missing-hint
response.cookie("session", token, { secure: true, httpOnly: true, sameSite: "lax" });
