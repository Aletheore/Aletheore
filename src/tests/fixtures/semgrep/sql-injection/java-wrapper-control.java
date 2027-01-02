class RouteRunner {
    void execute(Object request) { }

    void dispatch(RouteRunner routes, Object request) {
        // ok: sql-injection-java-hint
        routes.execute(request);
    }
}
