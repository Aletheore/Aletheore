// ruleid-next-line: cookie-flags-missing-hint
res.cookie("session", token);
// ok: cookie-flags-missing-hint
res.cookie("session", token, { secure: true, httpOnly: true, sameSite: "lax" });
