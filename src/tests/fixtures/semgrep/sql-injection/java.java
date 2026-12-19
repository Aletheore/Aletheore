// ruleid-next-line: sql-injection-java-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = '" + request.getParameter("name") + "'");
// ok: sql-injection-java-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = ?");
String name = request.getParameter("name");
String sql = "SELECT * FROM accounts WHERE name = '" + name + "'";
// The untyped execute name alone is not enough to establish a JDBC sink.
statement.execute(sql);
String headerQuery = "SELECT * FROM accounts WHERE name = '" + request.getHeader("X-Account") + "'";
// ruleid-next-line: sql-injection-java-hint
connection.prepareStatement(headerQuery);
