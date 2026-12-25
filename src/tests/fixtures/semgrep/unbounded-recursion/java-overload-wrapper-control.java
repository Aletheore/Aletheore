class ApiOverloads {
    // ok: java-unbounded-recursion
    static Object dispatch(Object value) {
        if (value instanceof String) {
            return dispatch((String) value);
        }
        return value;
    }

    static Object dispatch(String value) { return value; }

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

    // ok: java-unbounded-recursion
    public String render(Object object) {
        ModelAndView modelAndView = (ModelAndView) object;
        return render(modelAndView);
    }

    public String render(ModelAndView modelAndView) {
        return "";
    }

    // ok: java-unbounded-recursion
    protected void customizeConnection(URLConnection connection) {
        if (connection instanceof HttpURLConnection) {
            customizeConnection((HttpURLConnection) connection);
        }
    }

    protected void customizeConnection(HttpURLConnection connection) {}

    // ok: java-unbounded-recursion
    public AbstractFileResolvingResource getResource(HttpServletRequest request) {
        String resolvedPath = resolvePath(request);
        return getResource(resolvedPath);
    }

    protected AbstractFileResolvingResource getResource(String path) { return null; }

    // ok: java-unbounded-recursion
    public static void copy(InputStream input, Writer output) {
        InputStreamReader reader = new InputStreamReader(input);
        copy(reader, output);
    }

    public static void copy(Reader reader, Writer output) {}

    // ok: java-unbounded-recursion
    public static File getFile(String location) {
        try {
            return getFile(new URL(location));
        } catch (Exception ignored) {
            return new File(location);
        }
    }

    public static File getFile(URL url) { return new File(""); }

    // ok: java-unbounded-recursion
    public void add(String route, String acceptType, Object target) {
        HttpMethod method = parseMethod(route);
        String path = parsePath(route);
        add(method, path, acceptType, target);
    }

    public void add(HttpMethod method, String path, String acceptType, Object target) {}
}
