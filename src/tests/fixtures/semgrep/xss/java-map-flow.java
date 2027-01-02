import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;

class MapProfileServlet {
    void render(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String input = request.getParameter("name");
        Map<String, String> values = new HashMap<>();
        values.put("unsafe", input);
        values.put("safe", "fixed");
        String output = values.get("unsafe");
        response.getWriter().write(output); // ruleid: java-xss-taint

        String safeOutput = values.get("safe");
        response.getWriter().write(safeOutput); // ok: java-xss-taint
    }
}
