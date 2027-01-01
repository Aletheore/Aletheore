public Response handleRequest(Request request) { client.Timeout = TimeSpan.FromSeconds(5); client.Send(request); }
