import org.springframework.web.bind.annotation.RequestBody;
import java.sql.Connection;
import java.sql.PreparedStatement;

class SearchRequest {
    String name;
}

class SpringTypedBodySql {
    private final Connection connection;

    SpringTypedBodySql(Connection connection) {
        this.connection = connection;
    }

    void unsafe(@RequestBody SearchRequest request) throws Exception {
        String query = "SELECT * FROM accounts WHERE name = '" + request.name + "'";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareStatement(query);
    }

    void safe(@RequestBody SearchRequest request) throws Exception {
        PreparedStatement prepared = connection.prepareStatement(
            "SELECT * FROM accounts WHERE name = ?");
        prepared.setString(1, request.name);
        // ok: sql-injection-java-hint
        prepared.executeQuery();
    }

    void unsafeQualified(
        @org.springframework.web.bind.annotation.RequestBody SearchRequest request
    ) throws Exception {
        String query = "SELECT * FROM accounts WHERE name = '" + request.name + "'";
        // ruleid-next-line: sql-injection-java-hint
        connection.prepareStatement(query);
    }
}
