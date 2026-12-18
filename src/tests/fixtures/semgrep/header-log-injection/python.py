# ruleid-next-line: header-log-injection-python-hint
response.set_header("X-Name", request.args.get("name"))
# ok: header-log-injection-python-hint
response.set_header("X-Name", "safe")
