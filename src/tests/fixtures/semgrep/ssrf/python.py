# ruleid-next-line: ssrf-python-hint
requests.get(request.args.get("url"))
# ruleid-next-line: ssrf-python-hint
requests.get(request.GET.get("url"))
# ok: ssrf-python-hint
requests.get("https://api.example.test/status")
