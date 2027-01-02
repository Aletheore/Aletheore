class Handler {
  byte[] read(Request request) throws Exception {
    return request.getInputStream().readAllBytes(); // ruleid: unbounded-request-stream-read
  }
  byte[] readBounded(Request request) throws Exception {
    return request.getInputStream().readNBytes(1024); // ok: unbounded-request-stream-read
  }
  String readLine(BufferedReader reader) throws Exception {
    return reader.readLine(); // ok: unbounded-request-stream-read
  }
  String readRequestLine(HttpServletRequest request) throws Exception {
    return request.getReader().readLine(); // ruleid: unbounded-request-stream-read
  }
}
