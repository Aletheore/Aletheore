import javax.servlet.http.HttpServletRequest;

class RequestAccess {
    String queryParam(HttpServletRequest request, String name) {
        // ok: header-log-injection-java-hint
        return request.getParameter(name);
    }
}
