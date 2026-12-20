// ok: ssrf-kotlin-hint -- URL construction alone is not a network operation
URL(request.getParameter("url"));
// ok: ssrf-kotlin-hint
URL("https://api.example.test/status");
val parsedTarget = URL(request.getParameter("url"))
// ruleid-next-line: ssrf-kotlin-hint
parsedTarget.openStream()
// ruleid-next-line: ssrf-kotlin-hint
URL(request.getParameter("url")).openStream();

suspend fun ktorFetch(call: ApplicationCall) {
    val target = call.request.queryParameters["url"]
    // ruleid-next-line: ssrf-kotlin-hint
    URL(target).openStream()
}
