# ruleid-next-line: ssrf-ruby-hint
URI.open(params[:url])
# ok: ssrf-ruby-hint
URI.open("https://api.example.test/status")
