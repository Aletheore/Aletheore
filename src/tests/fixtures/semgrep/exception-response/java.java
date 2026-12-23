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

    ResponseEntity<String> unsafeSpringHandler() {
        try {
            performOperation();
        } catch (Exception error) {
            return ResponseEntity.status(500).body(error.getMessage()); // ruleid: java-exception-text-in-http-response
        }
        return ResponseEntity.ok("OK");
    }

    ResponseEntity<String> safeSpringHandler() {
        try {
            performOperation();
        } catch (Exception error) {
            logException(error);
            return ResponseEntity.status(500).body("Request failed"); // ok: java-exception-text-in-http-response
        }
        return ResponseEntity.ok("OK");
    }
}
