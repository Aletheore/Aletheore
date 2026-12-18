class Handler {
  byte[] read(Request request) throws Exception {
    return request.getInputStream().readAllBytes(); // ruleid: unbounded-request-stream-read
  }
  String readLine(BufferedReader reader) throws Exception {
    return reader.readLine(); // ruleid: unbounded-request-stream-read
  }
}
