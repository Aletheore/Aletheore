# ruleid-next-line: ssrf-ruby-hint
URI.open(params[:url])
# ok: ssrf-ruby-hint
URI.open("https://api.example.test/status")
parsed_target = URI.parse(params[:url])
# ruleid-next-line: ssrf-ruby-hint
URI.open(parsed_target.to_s)
