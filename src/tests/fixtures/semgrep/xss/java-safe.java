import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import org.owasp.encoder.Encode;

class ProfileServlet {
    void render(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String name = Encode.forHtml(request.getParameter("name"));
        response.getWriter().write(name); // ok: java-xss-taint
        String legacyName = org.apache.commons.lang.StringEscapeUtils.escapeHtml(request.getParameter("legacyName"));
        response.getWriter().write(legacyName); // ok: java-xss-taint
    }
}
