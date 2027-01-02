public Response handleRequest(Request request) { client.setTimeout(Duration.ofSeconds(5)); client.send(request); }
