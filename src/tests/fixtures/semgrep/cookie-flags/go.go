// ruleid-next-line: cookie-flags-missing-hint
http.SetCookie(w, &http.Cookie{Name: "session", Value: token})
// ok: cookie-flags-missing-hint
http.SetCookie(w, &http.Cookie{Name: "session", Value: token, Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode})
