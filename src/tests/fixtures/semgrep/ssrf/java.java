// ok: ssrf-java-hint -- parsing a URL is not an outbound request
new URL(request.getParameter("url"));
// ok: ssrf-java-hint
new URL("https://api.example.test/status");
URL parsedTarget = new URL(request.getParameter("url"));
// ruleid-next-line: ssrf-java-hint
parsedTarget.openStream();
// ruleid-next-line: ssrf-java-hint
new URL(request.getParameter("url")).openStream();

class SpringProxyController {
    public URL proxy(@RequestParam("url") String target) throws Exception {
        // URL construction alone does not make a request.
        return new URL(target);
    }

    public InputStream fetch(@RequestParam("url") String target) throws Exception {
        // ruleid-next-line: ssrf-java-hint
        return new URL(target).openStream();
    }

    public InputStream fetchHeader(@RequestHeader("url") String target) throws Exception {
        // ruleid-next-line: ssrf-java-hint
        return new URL(target).openStream();
    }

    public InputStream fetchHeader(@RequestHeader("X-Target") String target) throws Exception {
        // ruleid-next-line: ssrf-java-hint
        return new URL(target).openStream();
    }

    public InputStream fetchCookie(@CookieValue("target") String target) throws Exception {
        // ruleid-next-line: ssrf-java-hint
        return new URL(target).openStream();
    }
}

class SpringWebClientProxyController {
    private WebClient webClient;

    public Mono<String> fetch(@RequestParam("url") String target) {
        // ruleid-next-line: ssrf-java-hint
        return webClient.get().uri(target).retrieve().bodyToMono(String.class);
    }

    public Mono<String> fetchFixed(@RequestParam("url") String ignoredTarget) {
        // ok: ssrf-java-hint
        return webClient.get().uri("https://api.example.test/status").retrieve().bodyToMono(String.class);
    }

    public Mono<String> fetchJson(@RequestBody String target) {
        // ruleid-next-line: ssrf-java-hint
        return webClient.post().uri(target).retrieve().bodyToMono(String.class);
    }

    public Mono<String> fetchJsonFixed(@RequestBody String ignoredTarget) {
        // ok: ssrf-java-hint
        return webClient.post().uri("https://api.example.test/status").retrieve().bodyToMono(String.class);
    }
}
