// ruleid-next-line: cookie-flags-missing-hint
res.cookie("session", token);
// ruleid-next-line: cookie-flags-missing-hint
res.cookie("session", token, { secure: true });
// ok: cookie-flags-missing-hint
res.cookie("session", token, { secure: true, httpOnly: true, sameSite: "lax" });

response.setHeader("Set-Cookie", `session=${token}`); // ruleid: cookie-flags-missing-hint
response.setHeader("Set-Cookie", `session=${token}; Secure; HttpOnly; SameSite=Lax`); // ok: cookie-flags-missing-hint
response.set("Set-Cookie: session=" + token); // ruleid: cookie-flags-missing-hint
response.add("Set-Cookie: session=" + token); // ruleid: cookie-flags-missing-hint

// ruleid-next-line: cookie-flags-missing-hint
response.setHeader(
  "Set-Cookie", `session=${token}`
);
// ok: cookie-flags-missing-hint
response.setHeader(
  "Set-Cookie", `session=${token}; Secure; HttpOnly; SameSite=Lax`
);
