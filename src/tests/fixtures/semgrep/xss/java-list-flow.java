import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

class ListProfileServlet {
    void render(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String input = request.getParameter("name");
        List<String> values = new ArrayList<>();
        values.add("safe");
        values.add(input);
        String output = values.get(1);
        response.getWriter().write(output); // ruleid: java-xss-taint

        List<String> safeValues = new ArrayList<>();
        safeValues.add(input);
        safeValues.add("safe");
        safeValues.remove(0);
        String safeOutput = safeValues.get(0);
        response.getWriter().write(safeOutput); // ok: java-xss-taint

        List<String> indexed = new ArrayList<>();
        indexed.add("safe");
        indexed.add(0, input);
        String indexedOutput = indexed.get(0);
        response.getWriter().write(indexedOutput); // ruleid: java-xss-taint
    }
}
