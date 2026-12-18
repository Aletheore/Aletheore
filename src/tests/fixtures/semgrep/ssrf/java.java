// ruleid-next-line: ssrf-java-hint
new URL(request.getParameter("url"));
// ok: ssrf-java-hint
new URL("https://api.example.test/status");
