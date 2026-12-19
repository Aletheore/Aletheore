request = get_request()
body = request.stream.read()  # ruleid: unbounded-request-stream-read
safe_body = request.stream.read(1024)  # ok: unbounded-request-stream-read
body_data = request.get_data(cache=False)  # ruleid: unbounded-request-stream-read
