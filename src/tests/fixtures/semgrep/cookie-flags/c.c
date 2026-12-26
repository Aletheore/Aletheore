// ruleid-next-line: cookie-flags-missing-hint
printf("Set-Cookie: session=%s\\r\\n", token);
// ok: cookie-flags-missing-hint
printf("Set-Cookie: session=%s; Secure; HttpOnly; SameSite=Lax\\r\\n", token);
