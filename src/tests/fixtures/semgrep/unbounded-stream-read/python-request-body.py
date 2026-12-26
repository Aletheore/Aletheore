def read_request(request):
    body = request.body.read()  # ruleid: python-unbounded-request-body-read
    return body


def read_request_with_cap(request):
    body = request.body.read(1024)  # ok: python-unbounded-request-body-read
    return body
