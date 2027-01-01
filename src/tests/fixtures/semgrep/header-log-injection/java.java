// ruleid-next-line: header-log-injection-java-hint
response.setHeader("X-Name", request.getParameter("name"));
// ok: header-log-injection-java-hint
response.setHeader("X-Name", "safe");
