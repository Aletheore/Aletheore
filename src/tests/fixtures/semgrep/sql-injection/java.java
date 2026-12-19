// ruleid-next-line: sql-injection-java-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = '" + request.getParameter("name") + "'");
// ok: sql-injection-java-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = ?");
String name = request.getParameter("name");
String sql = "SELECT * FROM accounts WHERE name = '" + name + "'";
// ruleid-next-line: sql-injection-java-hint
statement.execute(sql);
String headerQuery = "SELECT * FROM accounts WHERE name = '" + request.getHeader("X-Account") + "'";
// ruleid-next-line: sql-injection-java-hint
connection.prepareStatement(headerQuery);
