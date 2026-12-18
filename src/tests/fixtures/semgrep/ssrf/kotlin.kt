// ruleid-next-line: ssrf-kotlin-hint
URL(request.getParameter("url"));
// ok: ssrf-kotlin-hint
URL("https://api.example.test/status");
