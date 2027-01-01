def read_body(request)
  body = request.body.read # ruleid: ruby-unbounded-request-stream-read
  body
end

def read_chunk(request)
  request.body.read(1024) # ok: ruby-unbounded-request-stream-read
end
