import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Enumeration;
import java.util.Map;
import javax.servlet.http.HttpServletRequest;
import org.springframework.jdbc.core.JdbcTemplate;

class OverloadedSqlHandlers {
    void unsafeCallable(HttpServletRequest request, Connection connection) throws SQLException {
        String value = request.getHeader("X-Procedure");
        String sql = "{call " + value + "}";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareCall(sql, ResultSet.TYPE_FORWARD_ONLY, ResultSet.CONCUR_READ_ONLY);
    }

    void unsafeSpring(HttpServletRequest request, JdbcTemplate jdbc) {
        Map<String, String[]> params = request.getParameterMap();
        String value = params.get("name")[0];
        String sql = "SELECT id FROM users WHERE name='" + value + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.queryForObject(sql, Long.class);
    }

    void safeBoundQuery(HttpServletRequest request, JdbcTemplate jdbc) {
        String value = request.getParameter("name");
        // ok: sql-injection-java-hint
        jdbc.queryForObject("SELECT id FROM users WHERE name = ?", Long.class, value);
    }

    void unsafeOverloadedPreparedStatement(HttpServletRequest request, Connection connection) throws SQLException {
        String value = request.getParameter("name");
        String sql = "SELECT id FROM users WHERE name='" + value + "'";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareStatement(sql, ResultSet.TYPE_FORWARD_ONLY, ResultSet.CONCUR_READ_ONLY);
    }

    void unsafeSpringQueryList(HttpServletRequest request, JdbcTemplate jdbc) {
        String sql = "SELECT id FROM users WHERE name='" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.queryForList(sql);
    }

    void unsafeSpringQueryMap(HttpServletRequest request, JdbcTemplate jdbc) {
        String sql = "SELECT id FROM users WHERE name='" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.queryForMap(sql);
    }

    void unsafeSpringBatchUpdate(HttpServletRequest request, JdbcTemplate jdbc) {
        String sql = "UPDATE users SET name='" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.batchUpdate(sql);
    }

    void unsafeTypedSpringUpdate(HttpServletRequest request, JdbcTemplate jdbc) {
        String sql = "UPDATE users SET name='" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.update(sql);
    }

    void unsafeTypedSpringExecute(HttpServletRequest request, JdbcTemplate jdbc) {
        String sql = "DELETE FROM users WHERE name='" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        jdbc.execute(sql);
    }

    void safeTypedSpringUpdate(HttpServletRequest request, JdbcTemplate jdbc) {
        String value = request.getParameter("name");
        // ok: sql-injection-java-hint
        jdbc.update("UPDATE users SET name=? WHERE id=?", value, 1L);
    }

    void safeSpringBatchUpdate(JdbcTemplate jdbc) {
        // ok: sql-injection-java-hint
        jdbc.batchUpdate("UPDATE users SET status='active'");
    }

    void unsafeHeaderEnumeration(HttpServletRequest request, Connection connection) throws SQLException {
        Enumeration<String> values = request.getHeaders("X-Account");
        String value = values.nextElement();
        String sql = "SELECT id FROM users WHERE name='" + value + "'";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareStatement(sql);
    }

    void unsafeExecuteUpdateOverload(HttpServletRequest request, Connection connection) throws SQLException {
        String sql = "INSERT INTO users(name) VALUES ('" + request.getParameter("name") + "')";
        Statement statement = connection.createStatement();
        // ruleid-next-line: sql-injection-java-hint
        statement.executeUpdate(sql, Statement.RETURN_GENERATED_KEYS);
    }

    void safeFixedStatement(Connection connection) throws SQLException {
        Statement statement = connection.createStatement();
        // ok: sql-injection-java-hint
        statement.execute("DELETE FROM sessions WHERE expired=1", Statement.RETURN_GENERATED_KEYS);
    }

    void unsafeParameterArray(HttpServletRequest request, Connection connection) throws SQLException {
        String value = request.getParameterValues("name")[0];
        String sql = "SELECT id FROM users WHERE name='" + value + "'";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareStatement(sql);
    }

    void safeDigestUpdate(HttpServletRequest request, MessageDigest digest) {
        byte[] bytes = request.getParameter("name").getBytes();
        // ok: sql-injection-java-hint
        digest.update(bytes);
    }
}
