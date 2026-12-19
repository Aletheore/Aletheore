class ApiOverloads {
    // ok: java-unbounded-recursion
    static ApiOverloads create(String path) {
        return create(path, "text/html");
    }

    static ApiOverloads create(String path, String contentType) {
        return new ApiOverloads();
    }

    // ok: java-unbounded-recursion
    void cookie(String name, String value) {
        cookie(name, value, -1, false);
    }

    void cookie(String name, String value, int age, boolean secure) {
        // Terminal overload.
    }
}
