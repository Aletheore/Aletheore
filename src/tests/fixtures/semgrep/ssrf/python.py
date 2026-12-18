# ruleid-next-line: ssrf-python-hint
requests.get(request.args.get("url"))
# ok: ssrf-python-hint
requests.get("https://api.example.test/status")
