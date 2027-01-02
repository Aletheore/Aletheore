# ruleid-next-line: cookie-flags-missing-hint
cookies[:session] = token
# ok: cookie-flags-missing-hint
cookies[:session] = { value: token, secure: true, httponly: true, same_site: :lax }
