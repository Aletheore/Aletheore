import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;

class WrappedProfileServlet {
    void render(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String name = RequestValue.read(request, "name");
        response.getWriter().write(name); // ruleid: java-xss-taint
    }
}
