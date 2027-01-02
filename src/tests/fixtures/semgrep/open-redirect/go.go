// ruleid-next-line: open-redirect-go-hint
http.Redirect(w, r, r.URL.Query().Get("next"), http.StatusFound)
// ok: open-redirect-go-hint
http.Redirect(w, r, "/account", http.StatusFound)
