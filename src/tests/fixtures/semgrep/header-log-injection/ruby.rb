# ruleid-next-line: header-log-injection-ruby-hint
response.headers["X-Name"] = params[:name]
# ok: header-log-injection-ruby-hint
response.headers["X-Name"] = "safe"
