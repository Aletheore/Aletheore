import jakarta.servlet.http.HttpServletRequest;

class RequestValue {
    static String read(HttpServletRequest request, String key) {
        return request.getParameter(key);
    }
}
