class Handler {
  byte[] read(Request request) throws Exception {
    return request.getInputStream().readAllBytes(); // ruleid: unbounded-request-stream-read
  }
}
