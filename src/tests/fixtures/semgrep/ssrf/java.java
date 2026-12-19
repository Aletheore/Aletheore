// ruleid-next-line: ssrf-java-hint
new URL(request.getParameter("url"));
// ok: ssrf-java-hint
new URL("https://api.example.test/status");

class SpringProxyController {
    public URL proxy(@RequestParam("url") String target) throws Exception {
        // ruleid-next-line: ssrf-java-hint
        return new URL(target);
    }
}
