// ruleid-next-line: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = '" + request.getParameter("name") + "'")
// ok: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE name = ?")
val name = request.getParameter("name")
val sql = "SELECT * FROM accounts WHERE name = '$name'"
// ruleid-next-line: sql-injection-kotlin-hint
statement.execute(sql)
val headerQuery = "SELECT * FROM accounts WHERE name = '" + request.getHeader("X-Account") + "'"
// ruleid-next-line: sql-injection-kotlin-hint
connection.prepareStatement(headerQuery)
val safeId = request.getParameter("id")!!.toInt()
// ok: sql-injection-kotlin-hint
statement.executeQuery("SELECT * FROM accounts WHERE id = $safeId")

class SpringRequestPartController {
    fun find(@RequestPart("name") accountName: String) {
        val sql = "SELECT * FROM accounts WHERE name = '$accountName'"
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.query(sql, accountMapper)
    }
}

class SpringJdbcTemplateController {
    fun find(
        request: HttpServletRequest,
        jdbc: JdbcTemplate,
        named: NamedParameterJdbcTemplate,
        operations: JdbcOperations,
    ) {
        val value = request.getParameter("name")
        val sql = "SELECT * FROM accounts WHERE name = '" + value + "'"
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForObject(sql, String::class.java)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForList(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForMap(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForRowSet(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForLong(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.queryForInt(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.update(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        jdbc.batchUpdate(sql)
        // ruleid-next-line: sql-injection-kotlin-hint
        named.queryForObject(sql, mapOf("name" to value), String::class.java)
        // ruleid-next-line: sql-injection-kotlin-hint
        operations.update(sql)

        jdbc.queryForObject("SELECT * FROM accounts WHERE name = ?", value, String::class.java)
        jdbc.queryForList("SELECT * FROM accounts WHERE name = ?", value)
        named.queryForObject("SELECT * FROM accounts WHERE name = :name", mapOf("name" to value), String::class.java)
    }
}
