function exercisedByTest(req, res) {
    const url = req.query.url;
    fetch(url); // ok: ssrf-javascript-hint
    res.setHeader("x-test", url); // ok: header-log-injection-javascript-hint
}
