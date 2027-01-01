request = get_request()
body = request.stream.read()  # ruleid: python-unbounded-request-body-read
safe_body = request.stream.read(1024)  # ok: python-unbounded-request-body-read
body_data = request.get_data(cache=False)  # ruleid: python-unbounded-request-body-read
response_payload = resp.json()  # ok: python-unbounded-request-body-read
