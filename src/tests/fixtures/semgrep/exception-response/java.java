class ErrorEndpoint {
    void unsafeHandler(HttpServletResponse response) throws IOException {
        try {
            performOperation();
        } catch (Exception error) {
            response.getWriter().write(error.getMessage()); // ruleid: java-exception-text-in-http-response
        }
    }

    void safeHandler(HttpServletResponse response) throws IOException {
        try {
            performOperation();
        } catch (Exception error) {
            logException(error);
            response.getWriter().write("Request failed"); // ok: java-exception-text-in-http-response
        }
    }
}
