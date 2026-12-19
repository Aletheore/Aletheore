request = get_request()
body = request.body.read()  # ruleid: unbounded-request-stream-read
safe_body = request.body.read(1024)  # ok: unbounded-request-stream-read
