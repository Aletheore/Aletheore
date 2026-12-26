import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.util.Enumeration;
import javax.servlet.http.Cookie;
import javax.servlet.http.HttpServletRequest;

class ServletFileHandlers {
    void fromParameterValues(HttpServletRequest request) throws Exception {
        String path = request.getParameterValues("file")[0];
        // ruleid-next-line: path-traversal-java-hint
        new FileOutputStream(path, false);
    }

    void fromParameterMap(HttpServletRequest request) throws Exception {
        String path = request.getParameterMap().get("file")[0];
        // ruleid-next-line: path-traversal-java-hint
        new FileReader(path);
    }

    void fromHeader(HttpServletRequest request) throws Exception {
        String path = request.getHeader("X-File");
        // ruleid-next-line: path-traversal-java-hint
        new FileInputStream(path);
    }

    void fromHeaderEnumeration(HttpServletRequest request) throws Exception {
        Enumeration<String> headers = request.getHeaders("X-File");
        String path = headers.nextElement();
        // ruleid-next-line: path-traversal-java-hint
        new FileInputStream(path);
    }

    void unrelatedHeaderAndFixedFile(HttpServletRequest request) throws Exception {
        Enumeration<String> headers = request.getHeaders("X-Trace");
        headers.hasMoreElements();
        // ok: path-traversal-java-hint
        new FileInputStream("/srv/reports/fixed.txt");
    }

    void fromImportedCookie(HttpServletRequest request) throws Exception {
        Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (Cookie cookie : cookies) {
                String path = cookie.getValue();
                // ruleid-next-line: path-traversal-java-hint
                new FileReader(path);
            }
        }
    }

    void fromCookie(HttpServletRequest request) throws Exception {
        javax.servlet.http.Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (javax.servlet.http.Cookie cookie : cookies) {
                if (cookie.getName().equals("file")) {
                    String path = cookie.getValue();
                    // ruleid-next-line: path-traversal-java-hint
                    new FileInputStream(new File(path));
                }
            }
        }
    }

    void fixedPath() throws Exception {
        // ok: path-traversal-java-hint
        new FileInputStream("/srv/reports/fixed.txt");
    }

    void fullyQualified(HttpServletRequest request) throws Exception {
        String path = request.getRequestURI();
        // ruleid-next-line: path-traversal-java-hint
        new java.io.FileInputStream(new java.io.File(path));
    }
}
