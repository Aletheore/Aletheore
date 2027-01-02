// ruleid-next-line: header-log-injection-kotlin-hint
response.setHeader("X-Name", request.getParameter("name"));
// ok: header-log-injection-kotlin-hint
response.setHeader("X-Name", "safe");
