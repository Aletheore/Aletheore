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

class SpringAccountController {
    @GetMapping("/accounts")
    public List<Account> find(@RequestParam("name") String accountName) {
        String sql = "SELECT * FROM accounts WHERE name = '" + accountName + "'";
        // ruleid-next-line: sql-injection-java-hint
        return jdbc.query(sql, accountMapper);
    }

    @GetMapping("/safe-accounts")
    public List<Account> findSafe(@PathVariable("name") String accountName) {
        // ok: sql-injection-java-hint
        return jdbc.query("SELECT * FROM accounts WHERE name = ?", accountMapper, accountName);
    }

    @GetMapping("/accounts/{name}")
    public List<Account> findByPath(@PathVariable("name") String accountName) {
        String sql = "SELECT * FROM accounts WHERE name = '" + accountName + "'";
        // ruleid-next-line: sql-injection-java-hint
        return jdbc.query(sql, accountMapper);
    }
}
void numericIdIsNotSqlSyntax(HttpServletRequest request, JdbcTemplate jdbc) {
    int id = Integer.parseInt(request.getParameter("id"));
    // ok: sql-injection-java-hint
    jdbc.query("SELECT * FROM accounts WHERE id = " + id, rowMapper);

    long sequence = Long.parseLong(request.getParameter("sequence"));
    // ok: sql-injection-java-hint
    jdbc.query("SELECT * FROM accounts WHERE sequence = " + sequence, rowMapper);

    java.math.BigInteger bigId = new java.math.BigInteger(request.getParameter("bigId"));
    // ok: sql-injection-java-hint
    jdbc.query("SELECT * FROM accounts WHERE id = " + bigId, rowMapper);
}
