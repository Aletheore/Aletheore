# ruleid-next-line: header-log-injection-python-hint
response.set_header("X-Name", request.args.get("name"))
# ok: header-log-injection-python-hint
response.set_header("X-Name", "safe")
# ruleid-next-line: header-log-injection-python-hint
response.set_header("X-Name", request.data.get("name"))
# ok: header-log-injection-python-hint
response.set_header("X-Name", "fixed")
