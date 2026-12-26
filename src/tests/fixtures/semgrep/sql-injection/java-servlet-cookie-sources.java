import java.sql.Connection;
import java.sql.PreparedStatement;
import javax.servlet.http.Cookie;
import javax.servlet.http.HttpServletRequest;

class CookieSqlHandlers {
    void unsafeImportedCookie(HttpServletRequest request, Connection connection) throws Exception {
        Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (Cookie cookie : cookies) {
                String value = cookie.getValue();
                String sql = "SELECT id FROM accounts WHERE name='" + value + "'";
                // ruleid-next-line: sql-injection-java-hint
                connection.prepareStatement(sql);
            }
        }
    }

    void unsafeQualifiedCookie(HttpServletRequest request, Connection connection) throws Exception {
        javax.servlet.http.Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (javax.servlet.http.Cookie cookie : cookies) {
                String value = cookie.getValue();
                String sql = "SELECT id FROM accounts WHERE name='" + value + "'";
                // ruleid-next-line: sql-injection-java-hint
                connection.prepareStatement(sql);
            }
        }
    }

    void safeBoundCookieQuery(HttpServletRequest request, Connection connection) throws Exception {
        javax.servlet.http.Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (javax.servlet.http.Cookie cookie : cookies) {
                String value = cookie.getValue();
                // ok: sql-injection-java-hint
                PreparedStatement statement = connection.prepareStatement(
                    "SELECT id FROM accounts WHERE name = ?"
                );
                statement.setString(1, value);
            }
        }
    }
}
