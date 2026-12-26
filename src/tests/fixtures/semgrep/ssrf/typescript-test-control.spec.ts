function exercisedByTest(req: any, res: any) {
    const url = req.query.url;
    fetch(url); // ok: ssrf-typescript-hint
    res.setHeader("x-test", url); // ok: header-log-injection-typescript-hint
}
