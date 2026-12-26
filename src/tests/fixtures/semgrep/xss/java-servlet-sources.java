import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import org.owasp.esapi.ESAPI;

class SearchServlet {
    void render(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String name = request.getParameter("name");
        response.getWriter().println(name); // ruleid: java-xss-taint

        response.getWriter().write(request.getQueryString()); // ruleid: java-xss-taint

        String header = request.getHeader("X-Label");
        response.getWriter().printf("<p>%s</p>", header); // ruleid: java-xss-taint

        response.getWriter().format("<p>%s</p>", request.getParameter("format")); // ruleid: java-xss-taint

        String safe = ESAPI.encoder().encodeForHTML(request.getParameter("q"));
        response.getWriter().write(safe); // ok: java-xss-taint
    }
}
