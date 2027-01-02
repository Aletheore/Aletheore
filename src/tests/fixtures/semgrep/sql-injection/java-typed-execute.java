import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import javax.servlet.http.HttpServletRequest;

class QueryHandler {
    void handle(HttpServletRequest request, Connection connection) throws SQLException {
        Statement statement = connection.createStatement();
        String sql = "SELECT * FROM accounts WHERE name = '" + request.getParameter("name") + "'";
        // ruleid-next-line: sql-injection-java-hint
        statement.execute(sql);
    }
}
