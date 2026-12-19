// ok: ssrf-kotlin-hint -- URL construction alone is not a network operation
URL(request.getParameter("url"));
// ok: ssrf-kotlin-hint
URL("https://api.example.test/status");
// ruleid-next-line: ssrf-kotlin-hint
URL(request.getParameter("url")).openStream();
